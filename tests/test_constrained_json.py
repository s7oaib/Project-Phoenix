"""PHX-144 (ADR-324): every model call whose reply is parsed as JSON sends
temperature 0; only the verifier checks and the document capability tool request
also send their reply's schema; free-text calls send neither; the reply is still
checked exactly as before."""

import ast
import asyncio
from collections.abc import AsyncIterator
from pathlib import Path

import pytest

from phoenix.agents.responders import (
    GenerationRecord,
    ModelBinding,
    ResponderErrorCode,
    ResponderOutputError,
    _ChecksWire,
    _generate,
    _PlanWire,
    parse_json_object,
)
from phoenix.agents.triage import _TriageWire
from phoenix.models import colibri, ollama
from phoenix.models.lifecycle import ModelLifecycleManager
from phoenix.models.provider import (
    CancellationResult,
    CancellationStatus,
    GenerationChunk,
    GenerationRequest,
    GenerationResponse,
    MessageRole,
    ModelCapabilities,
    ModelMessage,
    ModelProvider,
    ProviderHealth,
    ProviderHealthStatus,
    TokenUsage,
)

ROOT = Path(__file__).resolve().parents[1]
AGENTS = ROOT / "phoenix" / "agents"


class CapturingProvider(ModelProvider):
    """Answers every request with ``reply`` and keeps the requests it saw."""

    def __init__(self, reply: str) -> None:
        super().__init__("ollama")
        self.reply = reply
        self.requests: list[GenerationRequest] = []

    async def health(self) -> ProviderHealth:
        return ProviderHealth(
            provider_id=self.provider_id, status=ProviderHealthStatus.HEALTHY
        )

    async def capabilities(self, model_id: str) -> ModelCapabilities:
        raise NotImplementedError

    async def generate(self, request: GenerationRequest) -> GenerationResponse:
        self.requests.append(request)
        return GenerationResponse(
            operation_id=request.operation_id,
            provider_id=self.provider_id,
            model_id=request.model_id,
            text=self.reply,
            finish_reason="stop",
            usage=TokenUsage(input_tokens=5, output_tokens=3),
        )

    def stream(self, request: GenerationRequest) -> AsyncIterator[GenerationChunk]:
        raise NotImplementedError

    async def cancel(self, operation_id: str) -> CancellationResult:
        return CancellationResult(
            operation_id=operation_id,
            provider_id=self.provider_id,
            status=CancellationStatus.ACCEPTED,
        )


def _binding(provider: ModelProvider) -> ModelBinding:
    records: list[GenerationRecord] = []
    return ModelBinding(
        agent_id="phoenix",
        provider=provider,
        model_id="qwen3.5:4b",
        lifecycle=ModelLifecycleManager(),
        max_output_tokens=256,
        max_output_chars=2000,
        record=records.append,
    )


def _request(**extra: object) -> GenerationRequest:
    return GenerationRequest(
        model_id="qwen3.5:4b",
        messages=(ModelMessage(role=MessageRole.USER, text="hi"),),
        **extra,  # type: ignore[arg-type]
    )


# ---- the helper


def test_a_json_call_sends_temperature_zero_but_no_schema_by_default() -> None:
    provider = CapturingProvider('{"steps": [{"objective": "x"}]}')
    asyncio.run(_generate(_binding(provider), "planner", "s", "u", contract=_PlanWire))
    (sent,) = provider.requests
    assert (sent.response_schema, sent.temperature) == (None, 0.0)


def test_a_constrained_call_sends_its_contract_schema_and_temperature_zero() -> None:
    provider = CapturingProvider('{"checks": []}')
    asyncio.run(
        _generate(
            _binding(provider), "verifier", "s", "u", contract=_ChecksWire, schema=True
        )
    )
    (sent,) = provider.requests
    assert sent.response_schema == _ChecksWire.model_json_schema()
    assert sent.temperature == 0.0


def test_a_free_text_call_sends_neither() -> None:
    provider = CapturingProvider("Paris.")
    asyncio.run(_generate(_binding(provider), "direct", "s", "u"))
    (sent,) = provider.requests
    assert (sent.response_schema, sent.temperature) == (None, None)


def test_a_reply_that_still_breaks_the_schema_fails_as_before() -> None:
    # The verifier slip seen live on 2026-11-20: three checks in one object.
    repeated = (
        '{"checks": [{"criterion": "a", "passed": true, "evidence_summary": "x",'
        ' "criterion": "b", "passed": true, "evidence_summary": "y"}]}'
    )
    provider = CapturingProvider(repeated)
    text = asyncio.run(
        _generate(
            _binding(provider), "verifier", "s", "u", contract=_ChecksWire, schema=True
        )
    )
    with pytest.raises(ResponderOutputError) as error:
        parse_json_object(text, _ChecksWire)
    assert error.value.code is ResponderErrorCode.SCHEMA


# ---- providers


def test_ollama_sends_the_schema_as_format_only_when_asked() -> None:
    schema = _TriageWire.model_json_schema()
    body = ollama._payload(
        _request(response_schema=schema, temperature=0.0), stream=False, think=False
    )
    assert body["format"] == schema
    assert body["options"] == {"temperature": 0.0}
    plain = ollama._payload(_request(), stream=False, think=False)
    assert "format" not in plain and "options" not in plain


def test_colibri_ignores_the_schema() -> None:
    schema = _TriageWire.model_json_schema()
    with_schema = colibri._payload(_request(response_schema=schema), stream=False)
    assert with_schema == colibri._payload(_request(), stream=False)
    assert "format" not in str(with_schema) and "schema" not in str(with_schema)


# ---- every call site (pins the wiring)


def _sites() -> list[tuple[str, str, str | None, bool]]:
    """Every _generate call: (file, role, contract expression or None, schema=True)."""
    found: list[tuple[str, str, str | None, bool]] = []
    for path in sorted(AGENTS.glob("*.py")):
        tree = ast.parse(path.read_text("utf-8"))
        for node in ast.walk(tree):
            if not (
                isinstance(node, ast.Call)
                and isinstance(node.func, ast.Name)
                and node.func.id == "_generate"
            ):
                continue
            role = ast.unparse(node.args[1])
            contract = next(
                (ast.unparse(k.value) for k in node.keywords if k.arg == "contract"),
                None,
            )
            schema = any(
                k.arg == "schema" and ast.unparse(k.value) == "True"
                for k in node.keywords
            )
            found.append((path.name, role, contract, schema))
    return found


def _calls() -> dict[tuple[str, str], tuple[str | None, bool]]:
    """(file, role) -> (contract expression or None, schema=True)."""
    return {(name, role): (c, s) for name, role, c, s in _sites()}


LENIENT = "_LenientChecksWire"
# Calls that also send their schema: the shape failures seen live.
CONSTRAINED = {
    # PHX-150 (ADR-330): triage and the planners, whose replies the user's own
    # "reply with exactly ..." instruction could otherwise override.
    ("triage.py", "TRIAGE_ROLE"),
    ("responders.py", "'planner'"),
    ("control_steps.py", "'planner'"),
    ("research_steps.py", "self.ROLE"),
    ("responders.py", "'verifier'"),
    ("capability_steps.py", "role"),  # the document/media tool request
    ("tool_steps.py", "'document_verifier'"),
    ("tool_steps.py", "role"),
    ("tool_steps.py", "'final_verifier'"),
    ("capability_steps.py", "'capability_verifier'"),
    ("control_steps.py", "'control_verifier'"),
    ("retrieval_steps.py", "'knowledge_verifier'"),
}
EXPECTED = {
    ("triage.py", "TRIAGE_ROLE"): "_TriageWire",
    ("responders.py", "'planner'"): "_PlanWire",
    ("responders.py", "'assignment'"): "_AssignmentsWire",
    ("responders.py", "'verifier'"): "_ChecksWire",
    ("tool_steps.py", "'document_specialist'"): "_ToolRequestEnvelope",
    ("tool_steps.py", "'document_verifier'"): LENIENT,
    ("tool_steps.py", "role"): LENIENT,
    ("tool_steps.py", "'final_verifier'"): LENIENT,
    ("capability_steps.py", "role"): (
        "_DocumentEnvelope if domain == RoutingDomain.DOCUMENTS else _MediaEnvelope"
    ),
    ("capability_steps.py", "'capability_verifier'"): LENIENT,
    ("control_steps.py", "'control_specialist'"): "_ControlEnvelope",
    ("control_steps.py", "'planner'"): "_PlanWire",
    ("control_steps.py", "'assignment'"): "_AssignmentsWire",
    ("control_steps.py", "'control_verifier'"): LENIENT,
    ("research_steps.py", "self.ROLE"): "_PlanWire",
    ("research_steps.py", "'research_specialist'"): "_SearchEnvelope",
    ("research_steps.py", "'research_answer'"): "_AnswerWire",
    ("retrieval_steps.py", "'knowledge_verifier'"): LENIENT,
}
FREE_TEXT = {
    ("responders.py", "'direct'"),
    ("responders.py", "role"),  # step specialists
    ("tool_steps.py", "'document_answer'"),
    ("capability_steps.py", "answer_role"),
    ("control_steps.py", "'control_answer'"),
    ("retrieval_steps.py", "'knowledge_answer'"),
    ("kaido.py", "KAIDO_ROLE"),
}


def test_every_json_call_passes_its_contract_and_free_text_calls_do_not() -> None:
    # No two calls in one file share a role, so the mapping below hides none.
    assert len(_sites()) == len(EXPECTED) + len(FREE_TEXT)
    calls = _calls()
    assert set(calls) == set(EXPECTED) | FREE_TEXT
    assert {key: calls[key][0] for key in EXPECTED} == EXPECTED
    assert all(calls[key] == (None, False) for key in FREE_TEXT)


def test_only_the_verifier_checks_and_capability_tool_request_send_a_schema() -> None:
    calls = _calls()
    assert {key for key, (_, schema) in calls.items() if schema} == CONSTRAINED
