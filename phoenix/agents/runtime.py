"""PHOENIX's model-backed mission runtime over the frozen orchestration contracts.

PhoenixRuntime is PHOENIX's own runtime (INV-001), not a second orchestrator: it
composes PhoenixOrchestrator, AIZEN, the router, task graph, handoffs and LEVI
without changing them. Steps are text-only unless the caller supplies a
FilesystemTool: then PHX-046 document steps may make one read-only P1 call through
ToolRegistry and PermissionEngine, with caller grants only (see tool_steps). No
persistence exists here (KAIDO: PHX-119, below). Every failure is
explicit (INV-021); COMPLETED requires every required LEVI verification to pass
(INV-008). WAITING_PERMISSION is a non-terminal outcome: the task stays there,
and a rerun with a grant is a new mission.

PHX-103 (ADR-087): with an optional event sink the runtime publishes live,
content-free progress (task, step, agent, tool, permission and verification
events; see mission_events), correlated by the mission's request ID and task
ID. Events carry IDs, states, codes and timings only. Publishing never blocks
or fails a mission: refusals are counted, never reported in the result.

PHX-105 (ADR-090): a request run without a path is triaged first (see triage):
one structured generation on the triage tier proposes DIRECT or COMPLEX, and
any triage failure except cancellation falls back to COMPLEX. MissionTrace
records who decided (``triage_outcome``) and, on fallback, the reason code;
PHOENIX's triage agent events carry the same closed values.

PHX-109 (ADR-093): a generation that fails transiently or structurally is
retried once, only with MAHORAGA's approval within its finite mission budget
(INV-009; see mission_recovery), and an AIZEN plan that still fails its schema
falls back to the DIRECT path. LEVI's rejection is never retried (INV-008).
MissionTrace records every recovery decision and recovery.* events publish them,
with closed values only (INV-022); exhaustion keeps the original failure code.

PHX-119 (ADR-155..158): with a KaidoMonitor the mission's one health probe
runs first and feeds KAIDO's hysteresis. While KAIDO is engaged (no provider
HEALTHY, or memory pressure), the mission is one T0 reply on the structured
provider within an 8K budget: no triage, plan, tools or LEVI, labelled
degraded and never verified. When MAHORAGA reports the mission's budget
exhausted (except for LEVI's own generation), the task ends FAILED with the
original codes and KAIDO may still answer, labelled the same way (the task
then ends DEGRADED); if KAIDO cannot, the mission keeps its original failure.
MissionTrace.kaido records it.

PHX-118 (ADR-100): LEVI passes a final answer deterministically, without the
final_verifier model, only when it repeats the verified output of a last
document step verbatim and that value is a bounded, clean span of the file read
(see final_grounding); every other final answer is verified as before. The
trace marks such a verification ``grounded``.

PHX-110 (ADR-130 to ADR-134): with a caller KnowledgeSource, a step assigned to
``knowledge_rag`` runs one PHOENIX-built P0 retrieval over the user's indexed
uploads and memories (see retrieval_steps). Sources reach the model only as
numbered guarded items; LEVI checks the citations against them, and the trace
records retrievals and the cited sources' provenance, never their content.

PHX-111 (ADR-135..139): with a WebResearchTool, web research steps search and
read pages only under the user's grant for the search provider; LEVI checks
their citations deterministically, and the final answer carries a Sources list.

PHX-120 (ADR-160): one phoenix-prompts-v5 set. The planner is research_planner
with a WebResearchTool, else the PHX-113 capability planner with capability
tools (which also describe the documents domain with the capability text), else
the v4 planner. Grants pass ``mission_grants`` (research, document and, with
capability tools, PHX-113 scopes).
PHX-112 (ADR-150): with an optional ControlStepRunner, computer_control steps
run permissioned browser, Windows UI, screenshot and terminal actions (see
control_steps), with control grants and exact P4 approvals from the caller
only. cancel() trips the mission's kill switch before it cancels the task.
PHX-121 (ADR-166): a mission whose allowed domains span more than one
capability family plans with the phoenix-prompts-v6 combined planner instead.

Task state is task-level: intermediate step verification runs while RUNNING, and
VERIFYING is the final-answer verification phase. Callers refresh capability
records; provider health is probed once per mission. No resource monitor exists
yet, so every registered candidate is treated as resource eligible.
"""

import asyncio
import os
import re
import time
from collections.abc import AsyncIterator, Awaitable, Callable, Mapping, Sequence
from contextlib import asynccontextmanager
from dataclasses import dataclass, field, replace
from enum import StrEnum
from types import MappingProxyType
from typing import Literal, Self, TypeVar
from uuid import uuid4

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    JsonValue,
    TypeAdapter,
    model_validator,
)

from phoenix.agents import control_prompts, prompts
from phoenix.agents.answer_stream import PartialAnswers, StreamingProvider
from phoenix.agents.capability_steps import (
    CapabilityCallRecord,
    CapabilityStepRunner,
    CapabilityTools,
    WrittenFileVerificationResponder,
    requires_written_file,
    wrote_file,
)
from phoenix.agents.chat_context import ContextSource, chat_prompt
from phoenix.agents.combined_planning import (
    CombinedPlanningResponder,
    capability_lines,
    combined,
)
from phoenix.agents.control_steps import (
    CONTROL_ACTOR_ID,
    CONTROL_TOOL_IDS,
    ControlApproval,
    ControlCallRecord,
    ControlEvidence,
    ControlMission,
    ControlStepRunner,
    PerformedActionVerificationResponder,
    SecretTextRefused,
    control_grants,
    performed_actions,
    requested_actions,
)
from phoenix.agents.failsafe import FailSafeDecision, FailSafeTrigger
from phoenix.agents.final_grounding import (
    GROUNDED_CHECK_ID,
    FinalGrounding,
    GroundedFinalVerificationResponder,
)
from phoenix.agents.handoff import HandoffBuilder, HandoffEnvelope
from phoenix.agents.kaido import (
    KAIDO_AGENT_ID,
    KAIDO_MAX_OUTPUT_TOKENS,
    KAIDO_ROLE,
    KAIDO_TIER,
    KAIDO_USABLE,
    KaidoMonitor,
    KaidoRecord,
    KaidoScope,
    activate,
    kaido_answer,
    within_budget,
)
from phoenix.agents.mission_events import (
    EventPublisher,
    EventSink,
    MissionEvents,
    Phase,
    elapsed_ms,
)
from phoenix.agents.mission_recovery import (
    MAX_RECOVERY_ACTIONS,
    RECOVERY_AGENT_ID,
    PolicyResponder,
    RecoveryClass,
    RecoveryOutcome,
    RecoveryRecord,
    RecoveryRole,
    classify,
    recovery_subject,
    retryable,
    summary,
    trigger,
)
from phoenix.agents.orchestrator import (
    CancellationResult,
    CancellationStatus,
    OrchestrationPath,
    PhoenixOrchestrator,
    PhoenixRequest,
    PhoenixResultKind,
)
from phoenix.agents.planner import (
    AizenPlan,
    AizenPlanner,
    PlanningRequest,
    PlanningResponder,
)
from phoenix.agents.quick_commands import QuickAnswerRecord, QuickCallRecord
from phoenix.agents.recovery import (
    MahoragaRecovery,
    MahoragaRecoveryError,
    RecoveryAction,
    RecoveryResult,
    RecoveryStatus,
)
from phoenix.agents.registry import AgentRegistry, build_default_agent_registry
from phoenix.agents.research_steps import (
    RESEARCH_ROLE,
    RESEARCH_TOOL_IDS,
    CapabilityPlanningResponder,
    ResearchCallRecord,
    ResearchEvidence,
    ResearchPlanningResponder,
    ResearchRateLimited,
    ResearchStepRunner,
    ResearchVerificationResponder,
    mission_grants,
    sources_footer,
)
from phoenix.agents.responders import (
    GenerationRecord,
    ModelBinding,
    ModelDirectResponder,
    ModelPlanningResponder,
    ModelSpecialistResponder,
    ModelStepAssignmentResponder,
    ResponderErrorCode,
    ResponderOutputError,
    StepAssignments,
)
from phoenix.agents.retrieval_steps import (
    KNOWLEDGE_TOOL_ID,
    CitedFinalVerificationResponder,
    KnowledgeEvidence,
    KnowledgeLedger,
    KnowledgeSource,
    KnowledgeStepRunner,
    KnowledgeVerificationResponder,
    MissionCitation,
    RetrievalRecord,
)
from phoenix.agents.router import (
    DOMAIN_AGENT_IDS,
    AgentModelRouter,
    AgentModelRoutingError,
    ModelRouteCandidate,
    NoEligibleModelError,
    PermissionRisk,
    ProviderRouteHealth,
    RouteDecision,
    RoutingDomain,
    RoutingRequest,
)
from phoenix.agents.task_graph import (
    TaskGraph,
    TaskState,
    TaskStateMachine,
    TaskStepDefinition,
    TaskTransition,
)
from phoenix.agents.tool_steps import (
    DOCUMENT_TOOL_IDS,
    DocumentStepRunner,
    DocumentVerificationResponder,
    FinalVerificationResponder,
    StepVerificationResponder,
    ToolCallRecord,
    ToolEvidence,
    ToolEvidenceVerificationResponder,
    ToolPermissionRequired,
    ToolStepFailed,
    ToolStepOutsideWorkspace,
    ToolStepRejected,
)

# Re-exported for callers that build document-step grants (PHX-046).
from phoenix.agents.tool_steps import DOCUMENT_TOOL_REASON as DOCUMENT_TOOL_REASON
from phoenix.agents.triage import (
    TRIAGE_ROLE,
    ModelTriageResponder,
    TriageFallbackReason,
    TriageOutcome,
    fallback_reason,
    rule_decides_direct,
    rule_wants_research,
)
from phoenix.agents.verifier import (
    LeviVerifier,
    VerificationResponder,
    VerificationResult,
    VerificationVerdict,
    verification_requirement_satisfied,
)
from phoenix.core.events import EventType
from phoenix.models.lifecycle import ModelLifecycleManager
from phoenix.models.provider import (
    Identifier,
    ModelProvider,
    ModelProviderError,
    ProviderHealthStatus,
    ProviderUnavailableError,
)
from phoenix.models.registry import CapabilityRequirements, ModelCapabilityRegistry
from phoenix.security.permissions import PermissionGrant, PermissionRequest
from phoenix.security.prompt_injection import (
    PromptInjectionError,
    PromptInjectionGuard,
)
from phoenix.tools.filesystem import FilesystemTool
from phoenix.tools.web_research import WebResearchTool

# Text-only specialist domains (PHX-029). PHX-046 adds DOCUMENTS only when the
# runtime holds a FilesystemTool.
TEXT_DOMAINS: tuple[RoutingDomain, ...] = (
    RoutingDomain.INTELLIGENCE,
    RoutingDomain.SCENARIO_ANALYSIS,
    RoutingDomain.BUILD_ENGINEERING,
)
FINAL_STEP_ID = "final"
_path = TypeAdapter(OrchestrationPath)
_identifier = TypeAdapter(Identifier)
_T = TypeVar("_T")
_Planned = tuple[tuple[RoutingDomain, ...], AizenPlan, StepAssignments]


_FILE_NAME = re.compile(r"\w\.[A-Za-z0-9]{2,5}\b")


def _uploaded_to_knowledge(
    plan: AizenPlan,
    assignments: StepAssignments,
    domains: tuple[RoutingDomain, ...],
) -> StepAssignments:
    """PHX-154 (ADR-334): a step that reads "uploaded" material, and names no
    workspace or file, searches the uploads, not the workspace. Applies only
    when knowledge search is offered; every other assignment is unchanged."""
    if RoutingDomain.KNOWLEDGE_RAG not in domains:
        return assignments
    uploads = {
        step.step_id
        for step in plan.steps
        if re.search(r"\buploaded\b", step.objective, re.IGNORECASE)
        and not re.search(r"\bworkspace\b", step.objective, re.IGNORECASE)
        and not _FILE_NAME.search(step.objective)
    }
    return assignments.model_copy(
        update={
            "assignments": tuple(
                item.model_copy(update={"domain": RoutingDomain.KNOWLEDGE_RAG})
                if item.step_id in uploads and item.domain == RoutingDomain.DOCUMENTS
                else item
                for item in assignments.assignments
            )
        }
    )


class _Value(BaseModel):
    model_config = ConfigDict(
        frozen=True, extra="forbid", revalidate_instances="always"
    )


class ModelCandidateRef(_Value):
    provider_id: Identifier
    model_id: Identifier


@dataclass(frozen=True)
class ModelTierTable:
    """Provisional ordered candidates per agent internal ID (docs/05 freeze gate)."""

    roles: Mapping[str, tuple[ModelCandidateRef, ...]]
    default: tuple[ModelCandidateRef, ...]

    def candidates(self, agent_id: str) -> tuple[ModelCandidateRef, ...]:
        return self.roles.get(agent_id, self.default)


# PHX-149 (ADR-329): the tier row for document steps that create a file.
DOCUMENT_WRITER_ROLE = "document_writer"
# PHX-152 (ADR-332): paused plans kept for approved re-runs; oldest dropped.
MAX_PAUSED_PLANS = 32

# PHX-134 (ADR-240): the tier of AIZEN's plan and PHOENIX's step assignment.
PLANNER_TIER_ENV = "PHOENIX_PLANNER_TIER"
PLANNER_TIERS = ("9b", "4b")
DEFAULT_PLANNER_TIER = "9b"


def planner_tier() -> str:
    """``PHOENIX_PLANNER_TIER``; unset or blank is the default. Any other value
    is refused, never guessed (ADR-241)."""
    value = os.environ.get(PLANNER_TIER_ENV, "").strip().lower()
    if not value:
        return DEFAULT_PLANNER_TIER
    if value not in PLANNER_TIERS:
        raise ValueError(
            f"{PLANNER_TIER_ENV} must be one of {', '.join(PLANNER_TIERS)}"
        )
    return value


def default_tier_table(planner: str | None = None) -> ModelTierTable:
    """MASTER_SPEC BLAZE-6 tiers; T0 is always the last fallback.

    ``planner`` (default ``planner_tier()``) sets only the ``strategist`` and
    ``assignment`` candidates; LEVI's verifier keeps T2 (ADR-240).
    """

    def refs(*models: str) -> tuple[ModelCandidateRef, ...]:
        return tuple(
            ModelCandidateRef(provider_id="ollama", model_id=model) for model in models
        )

    t0, t1, t2, code = "qwen3.5:2b", "qwen3.5:4b", "qwen3.5:9b", "qwen2.5-coder:7b"
    tier = planner_tier() if planner is None else planner
    if tier not in PLANNER_TIERS:
        raise ValueError(f"planner tier must be one of {', '.join(PLANNER_TIERS)}")
    plan = refs(t2, t1, t0) if tier == "9b" else refs(t1, t0)
    return ModelTierTable(
        roles=MappingProxyType(
            {
                "phoenix": refs(t1, t0),
                # PHX-047 (ADR-083): PHOENIX's step assignment runs on T2;
                # PHX-134 (ADR-240) can move it and AIZEN's plan to T1.
                "assignment": plan,
                # PHX-105 (ADR-090): PHOENIX's request triage, thinking off.
                TRIAGE_ROLE: refs(t1, t0),
                "strategist": plan,
                "verifier": refs(t2, t1, t0),
                # PHX-149 (ADR-329): a document step whose objective asks for a
                # new file; the 4B kept proposing a read there (audit D2).
                DOCUMENT_WRITER_ROLE: refs(t2, t1, t0),
                "build_engineer": refs(code, t2, t1, t0),
                # PHX-119 (ADR-155): KAIDO's degraded reply runs on T0 only.
                KAIDO_TIER: refs(t0),
            }
        ),
        default=refs(t1, t0),
    )


class RuntimeLimits(_Value):
    max_plan_steps: int = Field(default=4, strict=True, ge=1, le=8)
    # Structured roles (thinking off when structured providers are supplied).
    max_output_tokens: int = Field(default=2048, strict=True, gt=0)
    # PHX-047 (ADR-083): roles on the default providers think before answering
    # (text specialists and the final answer), so their cap leaves room for both.
    max_thinking_output_tokens: int = Field(default=4096, strict=True, gt=0)
    # UntrustedContentItem accepts at most 50,000 characters per item.
    max_output_chars: int = Field(default=20000, strict=True, gt=0, le=50000)
    mission_timeout_seconds: float = Field(default=1800.0, gt=0, allow_inf_nan=False)
    planning_timeout_seconds: float = Field(default=300.0, gt=0, allow_inf_nan=False)
    step_timeout_seconds: float = Field(default=300.0, gt=0, allow_inf_nan=False)
    verification_timeout_seconds: float = Field(
        default=300.0, gt=0, allow_inf_nan=False
    )
    # PHX-105: health probe, model selection and the one triage generation.
    triage_timeout_seconds: float = Field(default=60.0, gt=0, allow_inf_nan=False)
    # PHX-109: MAHORAGA's mission budget (0 disables recovery) and the wait
    # before a provider failure's health re-check and retry.
    max_recovery_actions: int = Field(
        default=MAX_RECOVERY_ACTIONS, strict=True, ge=0, le=MAX_RECOVERY_ACTIONS
    )
    recovery_backoff_seconds: float = Field(
        default=2.0, ge=0, le=30, allow_inf_nan=False
    )


class ControlRoleModelSelector:
    """The router's eligibility rules for control roles the router excludes.

    First candidate in caller order whose provider is HEALTHY and whose pair
    matches the capability requirements. Selection grants no authority.
    """

    def __init__(self, capability_registry: ModelCapabilityRegistry) -> None:
        self._capabilities = capability_registry

    def select(
        self,
        candidates: Sequence[ModelCandidateRef],
        health: Mapping[str, ProviderHealthStatus],
        requirements: CapabilityRequirements,
    ) -> ModelCandidateRef:
        matching = {
            (record.provider_id, record.model_id)
            for record in self._capabilities.matching(requirements)
        }
        for candidate in candidates:
            if (
                health.get(candidate.provider_id) == ProviderHealthStatus.HEALTHY
                and (candidate.provider_id, candidate.model_id) in matching
            ):
                return candidate
        raise NoEligibleModelError("No eligible model candidate")


class MissionKind(StrEnum):
    COMPLETED = "completed"
    FAILED = "failed"
    CANCELLED = "cancelled"
    WAITING_PERMISSION = "waiting_permission"


class MissionFailureCode(StrEnum):
    PROVIDER_UNAVAILABLE = "provider_unavailable"
    PROVIDER_ERROR = "provider_error"
    RESPONDER_OUTPUT = "responder_output"
    PROMPT_BOUNDARY = "prompt_boundary"
    NO_ELIGIBLE_MODEL = "no_eligible_model"
    VERIFICATION_FAILED = "verification_failed"
    TIMEOUT = "timeout"
    TOOL_REJECTED = "tool_rejected"
    TOOL_FAILED = "tool_failed"
    # PHX-111 (ADR-138): the search provider throttled PHOENIX; never retried.
    RATE_LIMITED = "rate_limited"
    # PHX-123 (ADR-185): a P4 fill of secret-looking text; the owner types it.
    SECRET_TEXT_REFUSED = "secret_text_refused"
    # PHX-147 (ADR-327): a file path outside the workspace; Trust does not widen it.
    OUTSIDE_WORKSPACE = "outside_workspace"


class StepVerification(_Value):
    """PHX-118: ``grounded`` marks a final answer LEVI passed by its
    deterministic grounding check, without a model call (False before PHX-118).
    """

    step_id: Identifier
    agent_id: Identifier
    verification_id: Identifier
    verdict: VerificationVerdict
    grounded: bool = Field(default=False, strict=True)

    @model_validator(mode="after")
    def grounded_passes(self) -> Self:
        if self.grounded and self.verdict != VerificationVerdict.PASSED:
            raise ValueError("A grounded verification always passes")
        return self


class MissionTrace(_Value):
    """Observable evidence without prompts or outputs (hashes/counts only).

    PHX-105: ``triage_outcome`` says who decided ``path``. It is None in traces
    stored before PHX-105, and for a mission that ended before triage decided
    (cancelled, or the mission deadline), whose ``path`` is None too.
    ``triage_reason`` is a fallback's closed code, set only by the triage that
    fell back (a re-run that reuses that decision carries none).

    PHX-109: ``recoveries`` lists MAHORAGA's decisions in order. A recovered
    ``switch_agent`` means PHOENIX answered on the DIRECT path after AIZEN's
    plan failed: ``path`` stays the decided COMPLEX and the task never
    COMPLETED, so it never counts as COMPLEX success.

    PHX-110: ``retrievals`` lists each knowledge retrieval (IDs and counts) and
    ``citations`` the sources verified knowledge steps cited (provenance only,
    never content). Both default to empty for earlier traces.

    PHX-113: ``capability_calls`` holds the media and document tool calls;
    PHX-046 filesystem calls stay in ``tool_calls``.
    """

    prompt_set_version: Identifier
    path: OrchestrationPath | None
    task_id: Identifier | None = None
    states: tuple[TaskState, ...] = ()
    provider_health: tuple[ProviderRouteHealth, ...] = ()
    generations: tuple[GenerationRecord, ...] = ()
    verifications: tuple[StepVerification, ...] = ()
    tool_calls: tuple[ToolCallRecord, ...] = ()
    triage_outcome: TriageOutcome | None = None
    triage_reason: TriageFallbackReason | None = None
    recoveries: tuple[RecoveryRecord, ...] = ()
    # PHX-119: KAIDO's engagement for this mission, if any (never verified).
    kaido: KaidoRecord | None = None
    retrievals: tuple[RetrievalRecord, ...] = ()
    citations: tuple[MissionCitation, ...] = ()
    # PHX-111: one record per research call (IDs, statuses, counts, hashes).
    research_calls: tuple[ResearchCallRecord, ...] = ()
    capability_calls: tuple[CapabilityCallRecord, ...] = ()
    # PHX-112 (ADR-150): computer-control actions, IDs/codes/hashes only.
    control_calls: tuple[ControlCallRecord, ...] = ()
    # PHX-130 (ADR-220): a quick command's one link opening; such a mission
    # never triages, plans or calls a model (path None, label "quick").
    quick_calls: tuple[QuickCallRecord, ...] = ()
    # PHX-133 (ADR-237): a local-clock answer (time/date), no tool, no model.
    quick_answers: tuple[QuickAnswerRecord, ...] = ()

    @model_validator(mode="after")
    def consistent_triage(self) -> Self:
        if self.triage_reason is not None and (
            self.triage_outcome != TriageOutcome.FALLBACK
        ):
            raise ValueError("Only a triage fallback carries a reason")
        if self.triage_outcome is not None and self.path is None:
            raise ValueError("A triage outcome requires a path")
        if (
            self.triage_outcome == TriageOutcome.FALLBACK
            and self.path != OrchestrationPath.COMPLEX
        ):
            raise ValueError("A triage fallback takes the complex path")
        if (
            self.triage_outcome == TriageOutcome.RULE
            and self.path != OrchestrationPath.DIRECT
        ):
            raise ValueError("The pre-triage rule only takes the direct path")
        if any(record.direct_fallback for record in self.recoveries) and (
            self.path != OrchestrationPath.COMPLEX or TaskState.COMPLETED in self.states
        ):
            raise ValueError("A direct fallback never completes the complex task")
        kaido = self.kaido
        if kaido is not None:
            if kaido.answered and TaskState.COMPLETED in self.states:
                raise ValueError("A KAIDO answer never completes the task")
            if kaido.answered and self.states and self.states[-1] != TaskState.DEGRADED:
                raise ValueError("A task KAIDO answered for ends DEGRADED")
            if kaido.recovery_id is not None and not any(
                record.recovery_id == kaido.recovery_id
                and record.outcome == RecoveryOutcome.EXHAUSTED
                for record in self.recoveries
            ):
                raise ValueError("KAIDO's exhaustion evidence is not in the trace")
        return self


class MissionResult(_Value):
    """PHOENIX's user-facing outcome; only COMPLETED carries answer text.

    WAITING_PERMISSION carries the unattempted PermissionRequest (fixed reason,
    absolute resource) for the caller to decide on; never file content.
    """

    request_id: Identifier
    orchestrator_id: Literal["phoenix"] = "phoenix"
    kind: MissionKind
    text: str | None = Field(default=None, strict=True)
    failure_code: MissionFailureCode | None = None
    responder_error: ResponderErrorCode | None = None
    pending_permission: PermissionRequest | None = None
    trace: MissionTrace

    @model_validator(mode="after")
    def consistent_outcome(self) -> Self:
        if (self.kind == MissionKind.COMPLETED) != (self.text is not None):
            raise ValueError("Only completed missions carry text")
        if (self.kind == MissionKind.FAILED) != (self.failure_code is not None):
            raise ValueError("Only failed missions carry a failure code")
        if (self.failure_code == MissionFailureCode.RESPONDER_OUTPUT) != (
            self.responder_error is not None
        ):
            raise ValueError("Responder error requires a responder_output failure")
        if (self.kind == MissionKind.WAITING_PERMISSION) != (
            self.pending_permission is not None
        ):
            raise ValueError("Only waiting missions carry a pending permission")
        return self

    @property
    def citations(self) -> tuple[MissionCitation, ...]:
        """PHX-110: the sources behind the answer, in citation order."""
        return self.trace.citations


class PhoenixRuntimeError(Exception):
    """A runtime contract or mission lifetime requirement was violated."""


class DuplicateMissionError(PhoenixRuntimeError):
    """The same request ID is already an active mission on this runtime."""


class _VerificationFailed(Exception):
    pass


@dataclass
class _Mission:
    task: asyncio.Task[object]
    cancellation_requested: bool = False
    # PHX-112: the mission's control state; cancel() trips its kill switch.
    control: ControlMission | None = None


@dataclass
class _Evidence:
    path: OrchestrationPath | None
    triage_outcome: TriageOutcome | None = None
    triage_reason: TriageFallbackReason | None = None
    machine: TaskStateMachine | None = None
    health: tuple[ProviderRouteHealth, ...] = ()
    generations: list[GenerationRecord] = field(default_factory=list)
    verifications: list[StepVerification] = field(default_factory=list)
    tool_calls: list[ToolCallRecord] = field(default_factory=list)
    control_calls: list[ControlCallRecord] = field(default_factory=list)
    recoveries: list[RecoveryRecord] = field(default_factory=list)
    research_calls: list[ResearchCallRecord] = field(default_factory=list)
    capability_calls: list[CapabilityCallRecord] = field(default_factory=list)
    # PHX-109: a direct fallback already settled the failed task as FAILED.
    task_failed: bool = False
    # PHX-119: MAHORAGA's latest exhaustion evidence and the role it stopped.
    exhausted: tuple[RecoveryResult, RecoveryRole] | None = None
    kaido: KaidoRecord | None = None
    # PHX-110: retrievals and verified citations (cited text stays in memory).
    knowledge: KnowledgeLedger = field(default_factory=KnowledgeLedger)
    # PHX-140 (ADR-264): the caller's conversation context for DIRECT/KAIDO.
    context: ContextSource | None = None
    # PHX-152 (ADR-332): the offered domains, AIZEN plan and step assignments,
    # kept if the mission pauses for permission.
    planned: _Planned | None = None

    @property
    def recovery_actions(self) -> int:
        return sum(record.action is not None for record in self.recoveries)

    def settle(self, state: TaskState) -> TaskTransition | None:
        # An illegal edge here is a runtime defect: raise rather than skip it.
        if self.machine is not None:
            if self.task_failed and state == TaskState.FAILED:
                return None
            return self.machine.transition(state)
        return None

    def result(
        self,
        request: PhoenixRequest,
        kind: MissionKind,
        *,
        text: str | None = None,
        failure: MissionFailureCode | None = None,
        responder_error: ResponderErrorCode | None = None,
        pending: PermissionRequest | None = None,
    ) -> MissionResult:
        machine = self.machine
        return MissionResult(
            request_id=request.request_id,
            kind=kind,
            text=text,
            failure_code=failure,
            responder_error=responder_error,
            pending_permission=pending,
            trace=MissionTrace(
                prompt_set_version=prompts.PROMPT_SET_VERSION,
                path=self.path,
                task_id=None if machine is None else machine.task_id,
                states=()
                if machine is None
                else (
                    TaskState.CREATED,
                    *(record.to_state for record in machine.history),
                ),
                provider_health=self.health,
                generations=tuple(self.generations),
                verifications=tuple(self.verifications),
                tool_calls=tuple(self.tool_calls),
                triage_outcome=self.triage_outcome,
                triage_reason=self.triage_reason,
                recoveries=tuple(self.recoveries),
                kaido=self.kaido,
                retrievals=tuple(self.knowledge.records),
                citations=tuple(self.knowledge.citations),
                research_calls=tuple(self.research_calls),
                capability_calls=tuple(self.capability_calls),
                control_calls=tuple(self.control_calls),
            ),
        )


class PhoenixRuntime:
    """One process/event loop, one active mission per caller task, no workers.

    The caller supplies the path (DIRECT or COMPLEX), or none and PHOENIX
    triages the request (PHX-105). Cancellation is cooperative: a runtime
    cancel() yields a CANCELLED result; outside cancellation propagates.
    Callers may add their own deadlines on top of RuntimeLimits.

    structured_providers optionally serve the structured roles (PHOENIX direct
    and assignment, AIZEN, LEVI, and the PHX-047 document_specialist and
    document_answer turns), e.g. adapters constructed with thinking off
    (ADR-080); text specialists and the final answer always use providers.
    Each structured provider must share an ID with a default provider, whose
    health stands for the backend.

    filesystem_tool optionally enables read-only document steps under its
    explicit workspace root. Their grants come only from run()'s caller.
    research_tool optionally enables PHX-111 web research steps (see
    research_steps), with the same caller-only grants.

    capabilities optionally enables PHX-113 media and document steps (see
    capability_steps; their prompt text is part of phoenix-prompts-v5). Their
    grants also come only from run()'s caller.

    events optionally receives PHX-103 progress events (e.g. an EventBus). It
    must not block; anything it raises is swallowed and counted in
    dropped_events, so a mission never fails or waits because of it.

    kaido optionally enables PHX-119 KAIDO: the backend's one KaidoMonitor,
    shared with readiness. Without it no mission ever runs in KAIDO mode.
    knowledge optionally enables PHX-110 knowledge steps over the caller's
    KnowledgeSource; the knowledge_rag domain is offered to a mission only
    while the source has something indexed (see retrieval_steps).
    """

    def __init__(
        self,
        *,
        providers: Sequence[ModelProvider],
        structured_providers: Sequence[ModelProvider] = (),
        capability_registry: ModelCapabilityRegistry,
        lifecycle: ModelLifecycleManager,
        agent_registry: AgentRegistry | None = None,
        tier_table: ModelTierTable | None = None,
        limits: RuntimeLimits | None = None,
        filesystem_tool: FilesystemTool | None = None,
        events: EventSink | None = None,
        kaido: KaidoMonitor | None = None,
        knowledge: KnowledgeSource | None = None,
        research_tool: WebResearchTool | None = None,
        capabilities: CapabilityTools | None = None,
        control: ControlStepRunner | None = None,
        partial_answers: PartialAnswers | None = None,
    ) -> None:
        # PHX-132 (ADR-231): with partial_answers the DIRECT reply streams.
        self._partials = partial_answers
        # PHX-152 (ADR-332): paused missions' plans by request ID; memory only.
        self._paused: dict[str, tuple[str, _Planned]] = {}
        registry = (
            build_default_agent_registry() if agent_registry is None else agent_registry
        )
        self._agents = AgentRegistry.model_validate(registry.model_dump())
        self._providers = _by_id(providers)
        if not self._providers:
            raise PhoenixRuntimeError("At least one model provider is required")
        structured = _by_id(structured_providers)
        if not set(structured) <= set(self._providers):
            raise PhoenixRuntimeError("Structured provider has no default provider")
        self._structured = {**self._providers, **structured}
        self._lifecycle = lifecycle
        self._tiers = default_tier_table() if tier_table is None else tier_table
        self._limits = RuntimeLimits() if limits is None else limits
        self._orchestrator = PhoenixOrchestrator(self._agents)
        self._planner = AizenPlanner(self._agents)
        self._router = AgentModelRouter(self._agents, capability_registry)
        self._selector = ControlRoleModelSelector(capability_registry)
        self._capability_registry = capability_registry
        if kaido is not None and type(kaido) is not KaidoMonitor:
            raise PhoenixRuntimeError("Expected a KaidoMonitor")
        self._kaido = kaido
        self._handoffs = HandoffBuilder(self._agents)
        self._verifier = LeviVerifier(self._agents)
        self._guard = PromptInjectionGuard(self._agents)
        self._documents: DocumentStepRunner | None = None
        self._domains = TEXT_DOMAINS
        if filesystem_tool is not None:
            if type(filesystem_tool) is not FilesystemTool:
                raise PhoenixRuntimeError("Expected a FilesystemTool")
            self._documents = DocumentStepRunner(
                filesystem_tool,
                self._guard,
                max_read_bytes=self._limits.max_output_chars,
            )
            self._domains = (*TEXT_DOMAINS, RoutingDomain.DOCUMENTS)
        self._knowledge = (
            None if knowledge is None else KnowledgeStepRunner(knowledge, self._guard)
        )
        # PHX-111: web research steps only when the caller supplies the tool.
        self._research: ResearchStepRunner | None = None
        if research_tool is not None:
            if type(research_tool) is not WebResearchTool:
                raise PhoenixRuntimeError("Expected a WebResearchTool")
            self._research = ResearchStepRunner(research_tool, self._guard)
            self._domains = (*self._domains, RoutingDomain.WEB_RESEARCH)
        # PHX-113 (ADR-140): opt-in media and document steps.
        self._capabilities: CapabilityStepRunner | None = None
        # PHX-121: the media services the combined planner may list.
        self._media_services: tuple[str, ...] = ()
        if capabilities is not None:
            self._media_services = tuple(
                name
                for name, tool in (
                    ("spotify", capabilities.spotify),
                    ("youtube", capabilities.youtube),
                )
                if tool is not None
            )
            self._capabilities = CapabilityStepRunner(
                capabilities,
                self._guard,
                filesystem=filesystem_tool,
                max_read_bytes=self._limits.max_output_chars,
            )
            self._domains = tuple(
                dict.fromkeys((*self._domains, *self._capabilities.domains))
            )
        # PHX-120 (ADR-160): capability documents steps get the v5 capability
        # description; every other domain keeps its v5 description.
        self._descriptions: Mapping[str, str] = prompts.DOMAIN_DESCRIPTIONS
        if self._capabilities is not None and self._capabilities.handles(
            RoutingDomain.DOCUMENTS
        ):
            self._descriptions = {
                **prompts.DOMAIN_DESCRIPTIONS,
                RoutingDomain.DOCUMENTS.value: prompts.CAPABILITY_DOCUMENTS_DESCRIPTION,
            }
        # PHX-112 (ADR-150): computer-control steps only with an explicit runner.
        if control is not None and type(control) is not ControlStepRunner:
            raise PhoenixRuntimeError("Expected a ControlStepRunner")
        self._control_steps = control
        if control is not None:
            self._domains = (*self._domains, RoutingDomain.COMPUTER_CONTROL)
            # Train (PHX-112 with PHX-120): the assignment prompt describes the
            # computer_control domain with the approved control text.
            self._descriptions = {
                **self._descriptions,
                RoutingDomain.COMPUTER_CONTROL.value: (
                    control_prompts.CONTROL_DOMAIN_DESCRIPTION
                ),
            }
        try:
            self._recovery = MahoragaRecovery(self._agents)
        except MahoragaRecoveryError:
            raise PhoenixRuntimeError("MAHORAGA is absent from the registry") from None
        self._active: dict[str, _Mission] = {}
        self._loop: asyncio.AbstractEventLoop | None = None
        self._events = EventPublisher(events)

    @property
    def orchestrator_id(self) -> Literal["phoenix"]:
        return "phoenix"

    @property
    def active_request_ids(self) -> tuple[str, ...]:
        return tuple(sorted(self._active))

    @property
    def kaido(self) -> KaidoMonitor | None:
        return self._kaido

    @property
    def control_enabled(self) -> bool:
        """PHX-112: whether control grants and approvals are accepted."""
        return self._control_steps is not None

    @property
    def dropped_events(self) -> int:
        """Events the sink refused or that failed the allowlist (INV-022)."""
        return self._events.dropped

    def _planning_responder(
        self,
        binding: ModelBinding,
        domains: tuple[RoutingDomain, ...],
        max_steps: int,
    ) -> PlanningResponder:
        """AIZEN's planner for this mission's allowed domains.

        PHX-121 (ADR-166): more than one capability family plans with the v6
        combined planner, listing only the enabled capabilities. Otherwise, as
        before: PHX-111 research_planner with the tool; PHX-120 (ADR-160) the
        capability planner with PHX-113 capability steps; PHX-112 the control
        planner, which replaces the v4 planner; else the v4 planner.
        """
        control = self._control_steps
        if combined(domains):
            keys: list[str] = []
            if RoutingDomain.DOCUMENTS in domains:
                if self._documents is not None:
                    keys.append("documents")
                if self._capabilities is not None and self._capabilities.handles(
                    RoutingDomain.DOCUMENTS
                ):
                    keys += ["read_document", "create_document"]
            if RoutingDomain.KNOWLEDGE_RAG in domains:
                keys.append("knowledge_rag")
            if RoutingDomain.WEB_RESEARCH in domains:
                keys.append("web_research")
            if RoutingDomain.MEDIA in domains:
                keys += self._media_services
            if RoutingDomain.COMPUTER_CONTROL in domains and control is not None:
                keys += control.tool_kinds
            return CombinedPlanningResponder(
                binding, max_steps=max_steps, capabilities=capability_lines(keys)
            )
        if self._research is not None:
            return ResearchPlanningResponder(binding, max_steps=max_steps)
        if self._capabilities is not None:
            return CapabilityPlanningResponder(binding, max_steps=max_steps)
        if control is not None:
            return control.planning_responder(binding, max_steps=max_steps)
        return ModelPlanningResponder(binding, max_steps=max_steps)

    def _bind_loop(self) -> None:
        loop = asyncio.get_running_loop()
        if self._loop is not None and self._loop is not loop:
            raise PhoenixRuntimeError("Runtime belongs to another event loop")
        self._loop = loop

    async def run(
        self,
        request: PhoenixRequest,
        path: OrchestrationPath | None = None,
        *,
        grants: Sequence[PermissionGrant] = (),
        session_id: str | None = None,
        decided_by: TriageOutcome = TriageOutcome.CLIENT,
        approvals: Sequence[ControlApproval] = (),
        context: ContextSource | None = None,
        reuse_plan_of: str | None = None,
    ) -> MissionResult:
        """reuse_plan_of (PHX-152) names the paused request this one re-runs.

        grants and session_id are caller (user) evidence for document steps.

        PHX-112: with a ControlStepRunner, grants may also hold control-step
        grants (actor computer_control), and approvals the user's explicit
        decisions on exact P4 control requests; both come only from the caller.

        Without a path PHOENIX triages the request (PHX-105). With one,
        decided_by records who chose it: the caller (default), or an earlier
        triage whose decision a re-run reuses (DECIDED, or FALLBACK for
        COMPLEX). It is recorded only and changes nothing else.
        """
        self._bind_loop()
        if type(request) is not PhoenixRequest:
            raise PhoenixRuntimeError("Expected a PhoenixRequest")
        request = PhoenixRequest.model_validate(request)
        directive = None if path is None else _path.validate_python(path)
        try:
            decider = TriageOutcome(decided_by)
        except ValueError:
            raise PhoenixRuntimeError("Invalid path decision") from None
        if (directive is None and decider != TriageOutcome.CLIENT) or (
            decider == TriageOutcome.FALLBACK and directive != OrchestrationPath.COMPLEX
        ):
            raise PhoenixRuntimeError("Inconsistent path decision")
        control = self._control_steps
        try:
            if control is None:
                accepted = mission_grants(
                    grants, capabilities=self._capabilities is not None
                )
                if tuple(approvals):
                    raise ValueError("Approvals need computer-control steps")
                mission_control = None
            else:
                if type(grants) not in (tuple, list):
                    raise ValueError("Grants require an ordered sequence")
                others: list[object] = []
                controlling: list[object] = []
                for grant in grants:
                    is_control = getattr(grant, "actor_id", None) == CONTROL_ACTOR_ID
                    (controlling if is_control else others).append(grant)
                accepted = (
                    *mission_grants(
                        others, capabilities=self._capabilities is not None
                    ),
                    *control_grants(controlling),
                )
                mission_control = control.mission(approvals)
            session = (
                None if session_id is None else _identifier.validate_python(session_id)
            )
        except ValueError:
            raise PhoenixRuntimeError("Invalid caller permission evidence") from None
        if request.request_id in self._active:
            raise DuplicateMissionError("Request ID is already an active mission")
        task = asyncio.current_task()
        if task is None:
            raise PhoenixRuntimeError("A mission requires a caller task")
        if any(active.task is task for active in self._active.values()):
            raise PhoenixRuntimeError("Caller task already owns an active mission")
        mission = _Mission(task, control=mission_control)
        self._active[request.request_id] = mission
        evidence = _Evidence(directive, context=context)
        paused = (
            None if reuse_plan_of is None else self._paused.pop(reuse_plan_of, None)
        )
        if paused is not None and paused[0] == request.text:
            evidence.planned = paused[1]
        if directive is not None:
            evidence.triage_outcome = decider
        events = MissionEvents(self._events, request.request_id)
        try:
            async with asyncio.timeout(self._limits.mission_timeout_seconds):
                engaged = await self._kaido_engaged(evidence)
                if engaged is not None:
                    text = await self._kaido_reply(
                        request, evidence, events, engaged, scope="process"
                    )
                else:
                    try:
                        if directive is None:
                            directive = await self._triage(request, evidence, events)
                        if directive == OrchestrationPath.DIRECT:
                            text = await self._direct(request, evidence, events)
                        else:
                            text = await self._complex(
                                request,
                                evidence,
                                events,
                                accepted,
                                session,
                                mission.control,
                            )
                    except (ResponderOutputError, ModelProviderError) as error:
                        text = await self._after_exhaustion(
                            request, evidence, events, error
                        )
            return evidence.result(request, MissionKind.COMPLETED, text=text)
        except asyncio.CancelledError:
            await _state_changed(events, evidence.settle(TaskState.CANCELLED))
            if mission.cancellation_requested and task.uncancel() == 0:
                return evidence.result(request, MissionKind.CANCELLED)
            raise
        except ResponderOutputError as error:
            return await self._failed(
                request,
                evidence,
                events,
                MissionFailureCode.RESPONDER_OUTPUT,
                responder_error=error.code,
            )
        except ToolPermissionRequired as pending:
            if evidence.planned is not None:
                self._paused[request.request_id] = (request.text, evidence.planned)
                while len(self._paused) > MAX_PAUSED_PLANS:
                    del self._paused[next(iter(self._paused))]
            # Non-terminal: the task waits; a rerun with a grant is a new mission.
            await _state_changed(events, evidence.settle(TaskState.WAITING_PERMISSION))
            return evidence.result(
                request, MissionKind.WAITING_PERMISSION, pending=pending.request
            )
        except Exception as error:
            code = _failure_code(error)
            if code is None:
                raise
            return await self._failed(request, evidence, events, code)
        finally:
            del self._active[request.request_id]

    @staticmethod
    async def _failed(
        request: PhoenixRequest,
        evidence: _Evidence,
        events: MissionEvents,
        code: MissionFailureCode,
        *,
        responder_error: ResponderErrorCode | None = None,
    ) -> MissionResult:
        codes: dict[str, JsonValue] = {"failure_code": code.value}
        if responder_error is not None:
            codes["responder_error"] = responder_error.value
        await _state_changed(events, evidence.settle(TaskState.FAILED), **codes)
        return evidence.result(
            request, MissionKind.FAILED, failure=code, responder_error=responder_error
        )

    async def cancel(self, request_id: str) -> CancellationResult:
        self._bind_loop()
        identity = _identifier.validate_python(request_id)
        mission = self._active.get(identity)
        if mission is None:
            return CancellationResult(
                request_id=identity, status=CancellationStatus.NOT_FOUND
            )
        if not mission.cancellation_requested:
            mission.cancellation_requested = True
            if mission.control is not None:
                # PHX-112 kill switch: no further control action starts.
                mission.control.kill.trip()
            mission.task.cancel()
        return CancellationResult(
            request_id=identity, status=CancellationStatus.ACCEPTED
        )

    async def _health(self, evidence: _Evidence) -> dict[str, ProviderHealthStatus]:
        return _healthy(await self._probe(evidence))

    async def _probe(self, evidence: _Evidence) -> dict[str, ProviderHealthStatus]:
        if evidence.health:
            # Probed once per mission: triage's probe also serves its path.
            return {item.provider_id: item.status for item in evidence.health}
        statuses: dict[str, ProviderHealthStatus] = {}
        for identity, provider in self._providers.items():
            try:
                report = await provider.health()
                status = (
                    report.status
                    if report.provider_id == identity
                    else ProviderHealthStatus.UNAVAILABLE
                )
            except ModelProviderError:
                status = ProviderHealthStatus.UNAVAILABLE
            statuses[identity] = status
        evidence.health = tuple(
            ProviderRouteHealth(provider_id=identity, status=status)
            for identity, status in statuses.items()
        )
        return statuses

    async def _kaido_engaged(self, evidence: _Evidence) -> FailSafeDecision | None:
        """PHX-119: this mission's one probe is also one KAIDO observation."""
        monitor = self._kaido
        if monitor is None:
            return None
        await monitor.observe(await self._probe(evidence))
        return monitor.decision

    def _kaido_binding(self, evidence: _Evidence) -> ModelBinding:
        """T0 on a HEALTHY or DEGRADED provider, structured, KAIDO's output cap."""
        statuses = {item.provider_id: item.status for item in evidence.health}
        candidates = self._tiers.roles.get(KAIDO_TIER, self._tiers.default[-1:])
        usable = [
            ref for ref in candidates if statuses.get(ref.provider_id) in KAIDO_USABLE
        ]
        if not usable:
            raise ProviderUnavailableError("No usable provider for KAIDO")
        for ref in usable:
            if self._capability_registry.get(ref.provider_id, ref.model_id) is not None:
                binding = self._binding(KAIDO_AGENT_ID, ref, evidence, structured=True)
                return replace(
                    binding,
                    max_output_tokens=min(
                        KAIDO_MAX_OUTPUT_TOKENS, self._limits.max_output_tokens
                    ),
                )
        raise NoEligibleModelError("No registered KAIDO model")

    async def _kaido_reply(
        self,
        request: PhoenixRequest,
        evidence: _Evidence,
        events: MissionEvents,
        decision: FailSafeDecision,
        *,
        scope: KaidoScope,
    ) -> str:
        """KAIDO's one degraded reply; the record says how it ended."""
        record: dict[str, object] = {
            "failsafe_id": decision.failsafe_id,
            "trigger": decision.trigger,
            "scope": scope,
            "capabilities": decision.enabled_capabilities,
            "recovery_id": decision.recovery_id,
        }
        evidence.kaido = KaidoRecord.model_validate({**record, "outcome": "failed"})
        await events.emit(
            EventType.PHOENIX_DEGRADED,
            agent_id=KAIDO_AGENT_ID,
            failsafe_id=decision.failsafe_id,
            kaido_scope=scope,
            trigger=decision.trigger.value,
        )
        if not within_budget(request.text):
            evidence.kaido = KaidoRecord.model_validate(
                {**record, "outcome": "declined"}
            )
            raise NoEligibleModelError("Request exceeds KAIDO's context budget")
        try:
            binding = self._kaido_binding(evidence)
        except (ProviderUnavailableError, NoEligibleModelError):
            evidence.kaido = KaidoRecord.model_validate(
                {**record, "outcome": "unavailable"}
            )
            raise
        # PHX-140 (ADR-264): KAIDO sees the same context when it fits.
        prompt = await chat_prompt(self._guard, request.text, evidence.context)
        if not within_budget(prompt):
            prompt = request.text
        async with _agent_phase(events, KAIDO_AGENT_ID, KAIDO_ROLE):
            text = await kaido_answer(binding, prompt)
        evidence.kaido = KaidoRecord.model_validate({**record, "outcome": "answered"})
        return text

    async def _after_exhaustion(
        self,
        request: PhoenixRequest,
        evidence: _Evidence,
        events: MissionEvents,
        error: ResponderOutputError | ModelProviderError,
    ) -> str:
        """PHX-119: KAIDO answers once MAHORAGA's mission budget is spent.

        Not after LEVI's own generation was exhausted: nothing replaces a
        verification that could not run. The task first ends FAILED with the
        original codes; if KAIDO cannot answer, the original failure stands.
        """
        exhausted = evidence.exhausted
        if (
            self._kaido is None
            or exhausted is None
            or evidence.kaido is not None
            or not retryable(error)
            or exhausted[1] == RecoveryRole.VERIFICATION
        ):
            raise error
        machine = evidence.machine
        if machine is not None and not evidence.task_failed:
            codes: dict[str, JsonValue] = {}
            if isinstance(error, ResponderOutputError):
                codes["failure_code"] = MissionFailureCode.RESPONDER_OUTPUT.value
                codes["responder_error"] = error.code.value
            else:
                code = _failure_code(error)
                assert code is not None  # provider failures always map
                codes["failure_code"] = code.value
            await _state_changed(events, machine.transition(TaskState.FAILED), **codes)
            evidence.task_failed = True
        decision = activate(
            self._kaido.failsafe, FailSafeTrigger.RECOVERY_EXHAUSTED, exhausted[0]
        )
        try:
            text = await self._kaido_reply(
                request, evidence, events, decision, scope="mission"
            )
        except Exception:
            raise error from None
        if machine is not None:
            # FAILED -> DEGRADED: the task failed; KAIDO's answer is degraded.
            await _transition(events, machine, TaskState.DEGRADED)
        return text

    def _binding(
        self,
        agent_id: str,
        ref: ModelCandidateRef,
        evidence: _Evidence,
        *,
        structured: bool = False,
    ) -> ModelBinding:
        providers = self._structured if structured else self._providers
        limits = self._limits
        return ModelBinding(
            agent_id=agent_id,
            provider=providers[ref.provider_id],
            model_id=ref.model_id,
            lifecycle=self._lifecycle,
            # max_output_chars still bounds the visible answer either way.
            max_output_tokens=limits.max_output_tokens
            if structured
            else limits.max_thinking_output_tokens,
            max_output_chars=self._limits.max_output_chars,
            record=evidence.generations.append,
        )

    def _control(
        self,
        agent_id: str,
        health: Mapping[str, ProviderHealthStatus],
        evidence: _Evidence,
        *,
        avoid: ModelCandidateRef | None = None,
        tier: str | None = None,
    ) -> ModelBinding:
        candidates = self._tiers.candidates(agent_id)
        if tier is not None:
            # A role-specific row, falling back to the agent's own row.
            candidates = self._tiers.roles.get(tier, candidates)
        if avoid is not None:
            # Prefer a model other than the producer's, keeping it as a fallback.
            candidates = (
                *(item for item in candidates if item != avoid),
                *(item for item in candidates if item == avoid),
            )
        ref = self._selector.select(candidates, health, CapabilityRequirements())
        return self._binding(agent_id, ref, evidence, structured=True)

    def _route(
        self, domain: RoutingDomain, health: Mapping[str, ProviderHealthStatus]
    ) -> RouteDecision:
        documents = domain in (RoutingDomain.DOCUMENTS, RoutingDomain.WEB_RESEARCH)
        return self._router.route(
            RoutingRequest(
                domain=domain,
                model_candidates=tuple(
                    ModelRouteCandidate(
                        provider_id=ref.provider_id,
                        model_id=ref.model_id,
                        resource_eligible=True,
                    )
                    for ref in self._tiers.candidates(DOMAIN_AGENT_IDS[domain])
                ),
                provider_health=tuple(
                    ProviderRouteHealth(provider_id=identity, status=status)
                    for identity, status in health.items()
                ),
                requirements=CapabilityRequirements(),
                # Descriptive only; PHX-113 steps may reach P2 tools.
                permission_risk=PermissionRisk.P2
                if self._capabilities is not None and self._capabilities.handles(domain)
                else PermissionRisk.P1
                if documents
                else PermissionRisk.P4
                if domain == RoutingDomain.COMPUTER_CONTROL
                else PermissionRisk.P0,
            )
        )

    async def _recovering(
        self,
        request: PhoenixRequest,
        evidence: _Evidence,
        events: MissionEvents,
        *,
        role: RecoveryRole,
        binding: ModelBinding,
        attempt: Callable[[ModelBinding], Awaitable[_T]],
        step_id: str | None = None,
        thinking: bool = False,
    ) -> _T:
        """One generation, retried at most once with MAHORAGA's approval (PHX-109).

        A provider failure waits ``recovery_backoff_seconds`` and retries only
        if that provider's health re-check passes. A thinking role's truncated
        output, or its unavailable provider (which covers a request that timed
        out while thinking, PHX-151), retries on the structured (think:false)
        provider when one is configured. The retry runs under the caller's
        deadlines, and LEVI still verifies whatever it produces.
        """
        try:
            return await attempt(binding)
        except Exception as error:
            if not retryable(error):
                raise
            failure = error
        recovery_class, responder_error = classify(failure)
        retry, action = binding, RecoveryAction.RETRY_SAME
        if thinking and (
            responder_error == ResponderErrorCode.TRUNCATED
            or recovery_class == RecoveryClass.PROVIDER_UNAVAILABLE
        ):
            structured = self._structured[binding.provider.provider_id]
            if structured is not binding.provider:
                retry = replace(binding, provider=structured)
                action = RecoveryAction.ADJUST_PARAMETERS
        async with self._recovery_action(
            request,
            evidence,
            events,
            failure,
            role=role,
            agent_id=binding.agent_id,
            action=action,
            step_id=step_id,
        ) as outcome:
            if recovery_class != RecoveryClass.RESPONDER_OUTPUT:
                await asyncio.sleep(self._limits.recovery_backoff_seconds)
                if not await self._provider_healthy(binding.provider.provider_id):
                    outcome[0] = RecoveryOutcome.UNAVAILABLE
                    raise failure
            return await attempt(retry)
        raise AssertionError("unreachable")  # pragma: no cover

    async def _direct_fallback(
        self,
        request: PhoenixRequest,
        evidence: _Evidence,
        events: MissionEvents,
        failure: ResponderOutputError,
    ) -> str:
        """PHOENIX answers directly after AIZEN's plan failed (PHX-109).

        The COMPLEX task ends FAILED with the plan's codes; the answer is
        PHOENIX's DIRECT output, never a verified COMPLEX result.
        """
        machine = evidence.machine
        assert machine is not None  # the complex task exists before planning
        async with self._recovery_action(
            request,
            evidence,
            events,
            failure,
            role=RecoveryRole.PLANNER,
            agent_id="strategist",
            action=RecoveryAction.SWITCH_AGENT,
        ):
            await _state_changed(
                events,
                machine.transition(TaskState.FAILED),
                failure_code=MissionFailureCode.RESPONDER_OUTPUT.value,
                responder_error=failure.code.value,
            )
            evidence.task_failed = True
            return await self._direct(request, evidence, events)
        raise AssertionError("unreachable")  # pragma: no cover

    @asynccontextmanager
    async def _recovery_action(
        self,
        request: PhoenixRequest,
        evidence: _Evidence,
        events: MissionEvents,
        failure: Exception,
        *,
        role: RecoveryRole,
        agent_id: str,
        action: RecoveryAction,
        step_id: str | None = None,
    ) -> AsyncIterator[list[RecoveryOutcome]]:
        """MAHORAGA approves one action or reports exhaustion; then it is recorded.

        Exhaustion (or a zero budget) re-raises the original failure. A body
        that fails again with a retryable failure also re-raises the original,
        so the mission keeps its first failure code; any other error propagates.
        """
        limit = self._limits.max_recovery_actions
        if limit == 0:
            raise failure
        recovery_class, responder_error = classify(failure)
        machine = evidence.machine
        subject = role.value if step_id is None else f"{step_id}-{role.value}"
        graph, handoff = recovery_subject(
            self._agents,
            self._handoffs,
            task_id=request.request_id if machine is None else machine.task_id,
            subject_id=subject,
            agent_id=agent_id,
            timeout_seconds=self._limits.step_timeout_seconds,
        )
        decision = await self._recovery.recover(
            graph=graph,
            handoff=handoff,
            trigger=trigger(recovery_class),
            failure_summary=summary(recovery_class, responder_error),
            attempts_used=evidence.recovery_actions,
            max_attempts=limit,
            max_replan_steps=1,
            responder=PolicyResponder(action),
        )
        fields: dict[str, JsonValue] = {
            "recovery_id": decision.recovery_id,
            "role": role.value,
            "recovery_class": recovery_class.value,
        }
        if step_id is not None:
            fields["step_id"] = step_id
        if responder_error is not None:
            fields["responder_error"] = responder_error.value
        record = {
            "recovery_id": decision.recovery_id,
            "role": role,
            "agent_id": agent_id,
            "step_id": step_id,
            "recovery_class": recovery_class,
            "responder_error": responder_error,
        }
        if decision.status == RecoveryStatus.EXHAUSTED:
            evidence.exhausted = (decision, role)
            evidence.recoveries.append(
                RecoveryRecord.model_validate(
                    {**record, "outcome": RecoveryOutcome.EXHAUSTED}
                )
            )
            await events.emit(
                EventType.RECOVERY_EXHAUSTED, agent_id=RECOVERY_AGENT_ID, **fields
            )
            raise failure
        assert decision.proposal is not None
        fields["action"] = decision.proposal.action.value
        record["action"] = decision.proposal.action
        # Recorded when approved, so a nested recovery (the direct fallback's
        # own retry) sees this action spent; the outcome is set on exit.
        index = len(evidence.recoveries)
        outcome = [RecoveryOutcome.FAILED]
        evidence.recoveries.append(
            RecoveryRecord.model_validate({**record, "outcome": outcome[0]})
        )
        await events.emit(
            EventType.RECOVERY_STARTED, agent_id=RECOVERY_AGENT_ID, **fields
        )
        clock = time.monotonic()
        try:
            yield outcome
            outcome[0] = RecoveryOutcome.RECOVERED
        except asyncio.CancelledError:
            outcome[0] = RecoveryOutcome.CANCELLED
            raise
        except Exception as error:
            if retryable(error):
                raise failure from None
            raise
        finally:
            evidence.recoveries[index] = RecoveryRecord.model_validate(
                {**record, "outcome": outcome[0]}
            )
            await events.emit(
                EventType.RECOVERY_COMPLETED,
                agent_id=RECOVERY_AGENT_ID,
                **fields,
                outcome=outcome[0].value,
                duration_ms=elapsed_ms(clock),
            )

    async def _provider_healthy(self, provider_id: str) -> bool:
        """The default instance's health stands for the backend (ADR-081)."""
        try:
            report = await self._providers[provider_id].health()
        except ModelProviderError:
            return False
        return (report.provider_id, report.status) == (
            provider_id,
            ProviderHealthStatus.HEALTHY,
        )

    async def _triage(
        self, request: PhoenixRequest, evidence: _Evidence, events: MissionEvents
    ) -> OrchestrationPath:
        """PHOENIX's path for a request without one (PHX-105, ADR-090).

        Any failure but cancellation falls back to COMPLEX: recorded in the
        trace and published as agent.failed (role triage) with the reason.
        """
        async with _agent_phase(events, "phoenix", TRIAGE_ROLE) as phase:
            # PHX-140 (ADR-266): a clearly current/online question goes to the
            # research planner when web research is enabled.
            if self._research is not None and rule_wants_research(request.text):
                evidence.triage_outcome = TriageOutcome.DECIDED
                evidence.path = OrchestrationPath.COMPLEX
                phase.result["triage_outcome"] = TriageOutcome.DECIDED.value
                phase.result["path"] = OrchestrationPath.COMPLEX.value
                return OrchestrationPath.COMPLEX
            # PHX-131 (ADR-225): a clearly simple request goes DIRECT by rule,
            # with no generation; anything else is triaged by the model.
            if rule_decides_direct(request.text):
                evidence.triage_outcome = TriageOutcome.RULE
                evidence.path = OrchestrationPath.DIRECT
                phase.result["triage_outcome"] = TriageOutcome.RULE.value
                phase.result["path"] = OrchestrationPath.DIRECT.value
                return OrchestrationPath.DIRECT
            try:
                async with asyncio.timeout(self._limits.triage_timeout_seconds):
                    health = await self._health(evidence)
                    responder = ModelTriageResponder(
                        self._control("phoenix", health, evidence, tier=TRIAGE_ROLE)
                    )
                    path = await responder.classify(request)
            except Exception as error:
                reason = fallback_reason(error)
                path = OrchestrationPath.COMPLEX
                evidence.triage_outcome = TriageOutcome.FALLBACK
                evidence.triage_reason = reason
                phase.done = EventType.AGENT_FAILED
                phase.result = {
                    "code": _event_code(error),
                    "triage_outcome": TriageOutcome.FALLBACK.value,
                    "triage_reason": reason.value,
                }
            else:
                evidence.triage_outcome = TriageOutcome.DECIDED
                phase.result["triage_outcome"] = TriageOutcome.DECIDED.value
            phase.result["path"] = path.value
            evidence.path = path
        return path

    async def _direct(
        self, request: PhoenixRequest, evidence: _Evidence, events: MissionEvents
    ) -> str:
        partials = self._partials
        attempts = 0

        async def delta(text: str) -> None:
            # PHX-132 (ADR-231): display text only; never stored or verified.
            assert partials is not None
            partials.feed(request.request_id, text)
            await events.emit(
                EventType.AGENT_STARTED,
                agent_id="phoenix",
                mission_id=request.request_id,
                answer_delta=text,
            )

        def streamed(binding: ModelBinding) -> ModelBinding:
            # Only the first attempt streams, so a recovery retry never
            # appends to an earlier attempt's text; the final answer is the
            # mission result either way (identical checks in _generate).
            nonlocal attempts
            attempts += 1
            if partials is None or attempts > 1:
                return binding
            partials.start(request.request_id)
            return replace(binding, provider=StreamingProvider(binding.provider, delta))

        # PHX-140 (ADR-264): the reply sees the conversation and memories as
        # guarded data; triage, plan and trace keep the user's own text.
        prompt = await chat_prompt(self._guard, request.text, evidence.context)
        asked = PhoenixRequest(request_id=request.request_id, text=prompt)
        async with _agent_phase(events, "phoenix", "direct"):
            health = await self._health(evidence)
            result = await self._recovering(
                request,
                evidence,
                events,
                role=RecoveryRole.DIRECT,
                binding=self._control("phoenix", health, evidence),
                attempt=lambda binding: self._orchestrator.execute(
                    asked,
                    OrchestrationPath.DIRECT,
                    direct_responder=ModelDirectResponder(streamed(binding)),
                ),
            )
        assert result.text is not None  # COMPLETED is the only direct outcome.
        return result.text

    async def _complex(
        self,
        request: PhoenixRequest,
        evidence: _Evidence,
        events: MissionEvents,
        grants: tuple[PermissionGrant, ...],
        session_id: str | None,
        control: ControlMission | None = None,
    ) -> str:
        limits = self._limits
        steps_runner = self._control_steps
        handover = await self._orchestrator.execute(request, OrchestrationPath.COMPLEX)
        if handover.kind != PhoenixResultKind.PLANNING_REQUIRED:
            raise PhoenixRuntimeError("Complex path did not require planning")
        machine = TaskStateMachine(str(uuid4()))
        evidence.machine = machine
        events.task_id = machine.task_id
        await events.emit(EventType.TASK_CREATED, path=OrchestrationPath.COMPLEX.value)
        await _transition(events, machine, TaskState.PLANNING)
        health = await self._health(evidence)
        domains = self._domains
        # PHX-110: knowledge steps are offered only while there is something
        # indexed to search.
        if self._knowledge is not None and await self._knowledge.available():
            domains = (*domains, RoutingDomain.KNOWLEDGE_RAG)

        # PHX-152 (ADR-332): an approved re-run keeps the paused plan while the
        # same domains are on offer; otherwise AIZEN plans again.
        reused = evidence.planned
        plan: AizenPlan | None = None
        if reused is not None and reused[0] == domains:
            _, plan, assignments = reused
        else:
            planning = PlanningRequest(
                request_id=request.request_id, objective=request.text
            )
            try:
                async with asyncio.timeout(limits.planning_timeout_seconds):
                    async with _agent_phase(events, "strategist", "planner"):
                        plan = await self._recovering(
                            request,
                            evidence,
                            events,
                            role=RecoveryRole.PLANNER,
                            binding=self._control("strategist", health, evidence),
                            attempt=lambda binding: self._planner.plan(
                                planning,
                                responder=self._planning_responder(
                                    binding, domains, limits.max_plan_steps
                                ),
                            ),
                        )
                    async with _agent_phase(events, "phoenix", "assignment"):
                        planned = plan
                        assignments = await self._recovering(
                            request,
                            evidence,
                            events,
                            role=RecoveryRole.ASSIGNMENT,
                            binding=self._control(
                                "phoenix", health, evidence, tier="assignment"
                            ),
                            attempt=lambda binding: ModelStepAssignmentResponder(
                                binding,
                                self._guard,
                                allowed_domains=domains,
                                descriptions=self._descriptions,
                            ).assign(planned),
                        )
            except ResponderOutputError as error:
                if plan is not None or error.code != ResponderErrorCode.SCHEMA:
                    raise
                # PHX-109: the plan failed its schema even after its retry.
                return await self._direct_fallback(request, evidence, events, error)
        assignments = _uploaded_to_knowledge(plan, assignments, domains)
        evidence.planned = (domains, plan, assignments)

        routes = {
            item.step_id: self._route(item.domain, health)
            for item in assignments.assignments
        }
        routes[FINAL_STEP_ID] = self._route(RoutingDomain.USER_INTERACTION, health)
        plan_ids = tuple(step.step_id for step in plan.steps)
        # PHX-113: capability steps replace PHX-046 document steps when enabled.
        capability = {
            step_id: route.domain
            for step_id, route in routes.items()
            if self._capabilities is not None
            and self._capabilities.handles(route.domain)
        }
        documents = {
            step_id
            for step_id, route in routes.items()
            if route.domain == RoutingDomain.DOCUMENTS and step_id not in capability
        }
        knowledge = {
            step_id
            for step_id, route in routes.items()
            if route.domain == RoutingDomain.KNOWLEDGE_RAG
        }
        research = {
            step_id
            for step_id, route in routes.items()
            if route.domain == RoutingDomain.WEB_RESEARCH
        }
        # PHX-112: computer-control steps (allowlisted only with a runner).
        controls = {
            step_id
            for step_id, route in routes.items()
            if route.domain == RoutingDomain.COMPUTER_CONTROL
        }
        # PHX-125 (ADR-195): every step that works on workspace documents.
        document_steps = documents | {
            step_id
            for step_id, domain in capability.items()
            if domain == RoutingDomain.DOCUMENTS
        }
        steps = [
            TaskStepDefinition(
                step_id=step.step_id,
                owner_agent_id=routes[step.step_id].agent_id,
                objective=step.objective,
                depends_on=plan_ids[index - 1 : index],
                input_refs=plan_ids[index - 1 : index],
                expected_output=CapabilityStepRunner.expected_output(
                    capability[step.step_id]
                )
                if step.step_id in capability
                else prompts.DOCUMENT_STEP_EXPECTED_OUTPUT
                if step.step_id in documents
                else prompts.KNOWLEDGE_STEP_EXPECTED_OUTPUT
                if step.step_id in knowledge
                else prompts.RESEARCH_STEP_EXPECTED_OUTPUT
                if step.step_id in research
                else control_prompts.CONTROL_STEP_EXPECTED_OUTPUT
                if step.step_id in controls
                else prompts.STEP_EXPECTED_OUTPUT,
                timeout_seconds=limits.step_timeout_seconds,
                completion_rule=CapabilityStepRunner.completion_rule(
                    capability[step.step_id]
                )
                if step.step_id in capability
                else prompts.DOCUMENT_STEP_COMPLETION_RULE
                if step.step_id in documents
                else prompts.KNOWLEDGE_STEP_COMPLETION_RULE
                if step.step_id in knowledge
                else prompts.RESEARCH_STEP_COMPLETION_RULE
                if step.step_id in research
                else control_prompts.CONTROL_STEP_COMPLETION_RULE
                if step.step_id in controls
                else prompts.STEP_COMPLETION_RULE,
            )
            for index, step in enumerate(plan.steps)
        ]
        steps.append(
            TaskStepDefinition(
                step_id=FINAL_STEP_ID,
                owner_agent_id=routes[FINAL_STEP_ID].agent_id,
                objective=prompts.FINAL_OBJECTIVE,
                depends_on=plan_ids[-1:],
                input_refs=plan_ids,
                expected_output=prompts.FINAL_EXPECTED_OUTPUT,
                timeout_seconds=limits.step_timeout_seconds,
                completion_rule=prompts.FINAL_COMPLETION_RULE,
            )
        )
        graph = TaskGraph.model_validate(
            {"task_id": machine.task_id, "steps": steps},
            context={"agent_registry": self._agents},
        )
        await _transition(events, machine, TaskState.READY)
        await _transition(events, machine, TaskState.RUNNING)

        outputs: dict[str, str] = {}
        # PHX-118: the verified tool evidence of each passed document step.
        verified_tools: dict[str, ToolEvidence] = {}
        cited: list[ResearchEvidence] = []
        for step_id in graph.topological_step_ids:
            step = graph.step(step_id)
            assert step is not None
            final = step_id == FINAL_STEP_ID
            decision = routes[step_id]
            step_clock = time.monotonic()
            await events.emit(
                EventType.STEP_STARTED,
                agent_id=decision.agent_id,
                step_id=step_id,
                domain=decision.domain.value,
                final=final,
            )
            producer = ModelCandidateRef(
                provider_id=decision.provider_id, model_id=decision.model_id
            )
            if step_id in document_steps and requires_written_file(step.objective):
                # PHX-149 (ADR-329): the file-creating step runs on the writer row;
                # LEVI's verifier then avoids this model as it does any producer.
                producer = self._selector.select(
                    self._tiers.candidates(DOCUMENT_WRITER_ROLE),
                    health,
                    CapabilityRequirements(),
                )
            handoff = self._handoffs.build(
                graph=graph,
                step_id=step_id,
                source_agent_id="phoenix",
                expected_output_schema=step.expected_output,
                verification_required=True,
                permission_scope=self._capabilities.tool_ids(capability[step_id])
                if self._capabilities is not None and step_id in capability
                else DOCUMENT_TOOL_IDS
                if step_id in documents
                else (KNOWLEDGE_TOOL_ID,)
                if step_id in knowledge
                else RESEARCH_TOOL_IDS
                if step_id in research
                else CONTROL_TOOL_IDS
                if step_id in controls
                else (),
            )
            # PHX-047: both document turns run on the structured providers;
            # PHX-110: so does the knowledge answer; PHX-111: so do both
            # research turns; PHX-112: so do both control turns.
            binding = self._binding(
                decision.agent_id,
                producer,
                evidence,
                structured=step_id in documents
                or step_id in capability
                or step_id in knowledge
                or step_id in research
                or step_id in controls,
            )
            prior = tuple((ref, outputs[ref]) for ref in step.input_refs)
            tool_evidence: ToolEvidence | None = None
            control_evidence: ControlEvidence | None = None
            knowledge_evidence: KnowledgeEvidence | None = None
            research_evidence: ResearchEvidence | None = None
            capability_levi: Callable[[ModelBinding], VerificationResponder] | None
            capability_levi = None
            # PHX-110: a knowledge step publishes the specialist phase (the
            # PHX-103 role allowlist is unchanged); its agent ID tells it apart.
            role = (
                "final_answer"
                if final
                else CapabilityStepRunner.role(capability[step_id])
                if step_id in capability
                else "document"
                if step_id in documents
                else RESEARCH_ROLE
                if step_id in research
                else "control"
                if step_id in controls
                else "specialist"
            )
            # Outside the step deadline, so a step timeout reports "timeout".
            async with _agent_phase(events, decision.agent_id, role, step_id):
                async with asyncio.timeout(step.timeout_seconds):
                    if step_id in controls:
                        # Allowlisted only with a runner; its mission state exists.
                        assert steps_runner is not None and control is not None
                        candidate, control_evidence = await steps_runner.perform(
                            binding,
                            self._guard,
                            handoff,
                            user_request=request.text,
                            evidence=prior,
                            grants=grants,
                            session_id=session_id,
                            mission=control,
                            record=evidence.control_calls.append,
                        )
                    elif self._capabilities is not None and step_id in capability:
                        # PHX-113: one permissioned call; not retried (PHX-109 R10).
                        candidate, capability_levi = await self._capabilities.perform(
                            binding,
                            handoff,
                            capability[step_id],
                            user_request=request.text,
                            evidence=prior,
                            grants=grants,
                            session_id=session_id,
                            record_tool=evidence.tool_calls.append,
                            record_capability=evidence.capability_calls.append,
                            events=events,
                        )
                    elif step_id in documents:
                        assert self._documents is not None  # allowlisted with a tool
                        candidate, tool_evidence = await self._documents.perform(
                            binding,
                            handoff,
                            user_request=request.text,
                            evidence=prior,
                            grants=grants,
                            session_id=session_id,
                            record=evidence.tool_calls.append,
                            events=events,
                        )
                    elif step_id in knowledge:
                        assert self._knowledge is not None  # offered with a source
                        (
                            candidate,
                            knowledge_evidence,
                        ) = await self._knowledge.perform(
                            binding,
                            handoff,
                            user_request=request.text,
                            evidence=prior,
                            ledger=evidence.knowledge,
                        )
                    elif step_id in research:
                        assert self._research is not None  # allowlisted with a tool
                        candidate, research_evidence = await self._research.perform(
                            binding,
                            handoff,
                            user_request=request.text,
                            evidence=prior,
                            grants=grants,
                            session_id=session_id,
                            record=evidence.research_calls.append,
                            events=events,
                        )
                    else:
                        candidate = await self._recovering(
                            request,
                            evidence,
                            events,
                            role=RecoveryRole.FINAL_ANSWER
                            if final
                            else RecoveryRole.SPECIALIST,
                            binding=binding,
                            attempt=_specialist(
                                self._guard, handoff, request.text, prior, final
                            ),
                            step_id=step_id,
                            thinking=True,
                        )
            if final:
                await _transition(events, machine, TaskState.VERIFYING)
            async with events.phase(
                EventType.VERIFICATION_STARTED,
                EventType.VERIFICATION_PASSED,
                agent_id="verifier",
                failed=_verification_failed,
                step_id=step_id,
            ) as check:
                verifier = self._control("verifier", health, evidence, avoid=producer)
                levi = capability_levi or _levi_responder(
                    self._guard,
                    request.text,
                    prior,
                    final,
                    tool_evidence,
                    grants,
                    FinalGrounding(
                        step_output=outputs[plan_ids[-1]],
                        evidence=verified_tools.get(plan_ids[-1]),
                        request=request.text,
                    )
                    if final
                    else None,
                    research_evidence=research_evidence,
                )
                if knowledge_evidence is not None or (
                    final and evidence.knowledge.records
                ):
                    levi = _knowledge_levi(
                        self._guard,
                        request.text,
                        prior,
                        knowledge_evidence,
                        evidence.knowledge,
                        levi,
                    )
                if control_evidence is not None:
                    assert steps_runner is not None
                    levi = _control_levi(
                        steps_runner,
                        self._guard,
                        request.text,
                        control_evidence,
                        grants,
                    )
                # PHX-125 (ADR-195): a document step that asks for a file, or the
                # answer of a document mission whose request asks for one, needs
                # a verified write tool call (of that step, or of the mission).
                if (
                    step_id in document_steps and requires_written_file(step.objective)
                ) or (final and document_steps and requires_written_file(request.text)):
                    levi = _written_levi(
                        levi,
                        wrote_file(
                            evidence.capability_calls, None if final else step_id
                        ),
                    )
                # PHX-128 (ADR-210): a control step whose objective asks for a
                # state-changing action, or the answer of a control mission whose
                # request asks for one, needs a verified matching control call
                # (of that step, or of the mission).
                actions = (
                    requested_actions(request.text)
                    if final and controls
                    else requested_actions(step.objective)
                    if step_id in controls
                    else ()
                )
                if actions:
                    levi = _performed_levi(
                        levi,
                        performed_actions(
                            evidence.control_calls,
                            actions,
                            None if final else step_id,
                        ),
                    )
                async with asyncio.timeout(limits.verification_timeout_seconds):
                    # PHX-109: only LEVI's failed generation is retried, never
                    # its verdict: a FAILED result returns from here as is.
                    verification = await self._recovering(
                        request,
                        evidence,
                        events,
                        role=RecoveryRole.VERIFICATION,
                        binding=verifier,
                        attempt=_verification(
                            self._verifier, graph, handoff, candidate, levi
                        ),
                        step_id=step_id,
                    )
                satisfied = verification_requirement_satisfied(handoff, verification)
                check.result = {
                    "verification_id": verification.verification_id,
                    "verdict": verification.verdict.value,
                }
                if not satisfied:
                    check.done = EventType.VERIFICATION_FAILED
                    check.result["code"] = MissionFailureCode.VERIFICATION_FAILED.value
            evidence.verifications.append(
                StepVerification(
                    step_id=step_id,
                    agent_id=decision.agent_id,
                    verification_id=verification.verification_id,
                    verdict=verification.verdict,
                    grounded=any(
                        check.check_id == GROUNDED_CHECK_ID
                        for check in verification.checks
                    ),
                )
            )
            if not satisfied:
                raise _VerificationFailed
            if knowledge_evidence is not None:
                evidence.knowledge.accept(knowledge_evidence, candidate)
            outputs[step_id] = candidate
            if tool_evidence is not None:
                verified_tools[step_id] = tool_evidence
            if research_evidence is not None:
                cited.append(research_evidence)
            await events.emit(
                EventType.STEP_COMPLETED,
                agent_id=decision.agent_id,
                step_id=step_id,
                duration_ms=elapsed_ms(step_clock),
            )
        await _transition(events, machine, TaskState.COMPLETED)
        # PHX-111 (ADR-139): the answer carries the LEVI-verified citations.
        footer = sources_footer(cited)
        if footer:
            return f"{outputs[FINAL_STEP_ID]}\n\n{footer}"
        return outputs[FINAL_STEP_ID]


def _specialist(
    guard: PromptInjectionGuard,
    handoff: HandoffEnvelope,
    user_request: str,
    prior: tuple[tuple[str, str], ...],
    final: bool,
) -> Callable[[ModelBinding], Awaitable[str]]:
    """One text step's generation on a given binding (PHX-109 retries it)."""

    def perform(binding: ModelBinding) -> Awaitable[str]:
        return ModelSpecialistResponder(binding, guard, final=final).perform(
            handoff, user_request=user_request, evidence=prior
        )

    return perform


def _levi_responder(
    guard: PromptInjectionGuard,
    user_request: str,
    prior: tuple[tuple[str, str], ...],
    final: bool,
    tool_evidence: ToolEvidence | None,
    grants: tuple[PermissionGrant, ...],
    grounding: FinalGrounding | None = None,
    research_evidence: ResearchEvidence | None = None,
) -> Callable[[ModelBinding], VerificationResponder]:
    """LEVI's responder for a step on a given binding."""

    def responder(verifier: ModelBinding) -> VerificationResponder:
        if research_evidence is not None:
            # PHX-111 (ADR-139): deterministic citation checks, no generation.
            return ResearchVerificationResponder(research_evidence, grants)
        if final:
            # PHX-047: LEVI's model sees the verified step outputs it judges.
            # PHX-118: a grounded final answer passes deterministically first.
            return GroundedFinalVerificationResponder(
                FinalVerificationResponder(
                    verifier, guard, original_request=user_request, evidence=prior
                ),
                guard,
                grounding,
            )
        if tool_evidence is None:
            # PHX-047: grounded in the earlier outputs this step saw, if any.
            return StepVerificationResponder(
                verifier, guard, original_request=user_request, evidence=prior
            )
        # PHX-047: LEVI's model sees the guarded tool output it verifies.
        return ToolEvidenceVerificationResponder(
            DocumentVerificationResponder(
                verifier,
                guard,
                original_request=user_request,
                evidence=tool_evidence,
            ),
            tool_evidence,
            grants,
        )

    return responder


def _knowledge_levi(
    guard: PromptInjectionGuard,
    user_request: str,
    prior: tuple[tuple[str, str], ...],
    knowledge: KnowledgeEvidence | None,
    ledger: KnowledgeLedger,
    default: Callable[[ModelBinding], VerificationResponder],
) -> Callable[[ModelBinding], VerificationResponder]:
    """PHX-110: LEVI for a knowledge step, or for the final answer of a
    mission that ran one (its citations must name verified sources)."""

    def responder(verifier: ModelBinding) -> VerificationResponder:
        if knowledge is not None:
            return KnowledgeVerificationResponder(
                verifier,
                guard,
                original_request=user_request,
                evidence=knowledge,
                prior=prior,
            )
        return CitedFinalVerificationResponder(default(verifier), ledger)

    return responder


def _control_levi(
    runner: ControlStepRunner,
    guard: PromptInjectionGuard,
    user_request: str,
    evidence: ControlEvidence,
    grants: tuple[PermissionGrant, ...],
) -> Callable[[ModelBinding], VerificationResponder]:
    """PHX-112: LEVI checks the control evidence, then its grounded model check."""

    def responder(verifier: ModelBinding) -> VerificationResponder:
        return runner.levi_responder(
            verifier,
            guard,
            original_request=user_request,
            evidence=evidence,
            grants=grants,
        )

    return responder


def _written_levi(
    default: Callable[[ModelBinding], VerificationResponder],
    written: bool,
) -> Callable[[ModelBinding], VerificationResponder]:
    """PHX-125 (ADR-195): no verified write, no pass; otherwise LEVI as before."""

    def responder(verifier: ModelBinding) -> VerificationResponder:
        return WrittenFileVerificationResponder(default(verifier), written=written)

    return responder


def _performed_levi(
    default: Callable[[ModelBinding], VerificationResponder],
    performed: bool,
) -> Callable[[ModelBinding], VerificationResponder]:
    """PHX-128 (ADR-210): no verified action, no pass; otherwise LEVI as before."""

    def responder(verifier: ModelBinding) -> VerificationResponder:
        return PerformedActionVerificationResponder(
            default(verifier), performed=performed
        )

    return responder


def _verification(
    verifier: LeviVerifier,
    graph: TaskGraph,
    handoff: HandoffEnvelope,
    candidate: str,
    levi: Callable[[ModelBinding], VerificationResponder],
) -> Callable[[ModelBinding], Awaitable[VerificationResult]]:
    """One LEVI verification on a given binding (PHX-109 retries it)."""

    def verify(binding: ModelBinding) -> Awaitable[VerificationResult]:
        return verifier.verify(
            graph=graph,
            handoff=handoff,
            candidate_output=candidate,
            responder=levi(binding),
        )

    return verify


def _healthy(
    statuses: dict[str, ProviderHealthStatus],
) -> dict[str, ProviderHealthStatus]:
    if ProviderHealthStatus.HEALTHY not in statuses.values():
        raise ProviderUnavailableError("No healthy model provider")
    return statuses


def _by_id(providers: Sequence[ModelProvider]) -> dict[str, ModelProvider]:
    found: dict[str, ModelProvider] = {}
    for provider in providers:
        if not isinstance(provider, ModelProvider):
            raise PhoenixRuntimeError("Expected ModelProvider instances")
        if provider.provider_id in found:
            raise PhoenixRuntimeError("Duplicate model provider ID")
        found[provider.provider_id] = provider
    return found


async def _state_changed(
    events: MissionEvents, transition: TaskTransition | None, **codes: JsonValue
) -> None:
    if transition is not None:
        await events.emit(
            EventType.TASK_STATE_CHANGED,
            agent_id=None,
            scope="task",
            from_state=transition.from_state.value,
            to_state=transition.to_state.value,
            **codes,
        )


async def _transition(
    events: MissionEvents, machine: TaskStateMachine, state: TaskState
) -> None:
    await _state_changed(events, machine.transition(state))


def _agent_phase(
    events: MissionEvents, agent_id: str, role: str, step_id: str | None = None
) -> Phase:
    """agent.started, then agent.completed or agent.failed (PHX-103)."""
    fields: dict[str, JsonValue] = {"role": role}
    if step_id is not None:
        fields["step_id"] = step_id
    phase = events.phase(
        EventType.AGENT_STARTED,
        EventType.AGENT_COMPLETED,
        agent_id=agent_id,
        failed=_agent_ended,
        **fields,
    )
    phase.result["outcome"] = "completed"
    return phase


def _agent_ended(error: BaseException) -> tuple[EventType, dict[str, JsonValue]]:
    if isinstance(error, ToolPermissionRequired):
        # The agent did its part; the step now waits for the user's decision.
        return EventType.AGENT_COMPLETED, {"outcome": "waiting_permission"}
    return EventType.AGENT_FAILED, {"code": _event_code(error)}


def _verification_failed(
    error: BaseException,
) -> tuple[EventType, dict[str, JsonValue]]:
    return EventType.VERIFICATION_FAILED, {"code": _event_code(error)}


def _event_code(error: BaseException) -> str:
    """A closed code for an event; the mission's own result is unaffected.

    Cancellation, including a mission or planning deadline cutting a phase
    short, is "cancelled"; the task's terminal event carries the final code.
    """
    if isinstance(error, asyncio.CancelledError):
        return "cancelled"
    if isinstance(error, ResponderOutputError):
        return MissionFailureCode.RESPONDER_OUTPUT.value
    code = _failure_code(error) if isinstance(error, Exception) else None
    return "internal_error" if code is None else code.value


def _failure_code(error: Exception) -> MissionFailureCode | None:
    """Known explicit failures only; anything else is a defect and propagates."""
    if isinstance(error, TimeoutError):
        return MissionFailureCode.TIMEOUT
    if isinstance(error, ProviderUnavailableError):
        return MissionFailureCode.PROVIDER_UNAVAILABLE
    if isinstance(error, ModelProviderError):
        return MissionFailureCode.PROVIDER_ERROR
    if isinstance(error, PromptInjectionError):
        return MissionFailureCode.PROMPT_BOUNDARY
    if isinstance(error, AgentModelRoutingError):
        return MissionFailureCode.NO_ELIGIBLE_MODEL
    if isinstance(error, _VerificationFailed):
        return MissionFailureCode.VERIFICATION_FAILED
    if isinstance(error, SecretTextRefused):
        return MissionFailureCode.SECRET_TEXT_REFUSED
    if isinstance(error, ToolStepOutsideWorkspace):
        return MissionFailureCode.OUTSIDE_WORKSPACE
    if isinstance(error, ToolStepRejected):
        return MissionFailureCode.TOOL_REJECTED
    if isinstance(error, ResearchRateLimited):
        return MissionFailureCode.RATE_LIMITED
    if isinstance(error, ToolStepFailed):
        return MissionFailureCode.TOOL_FAILED
    return None
