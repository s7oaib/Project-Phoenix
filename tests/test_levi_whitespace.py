"""PHX-145 (ADR-325): LEVI compares a step's tool output and candidate without
surrounding whitespace, so a file's final newline cannot fail a correct answer."""

import asyncio
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from phoenix.agents import capability_steps
from phoenix.agents.capability_steps import CapabilityVerificationResponder
from phoenix.agents.control_steps import ControlVerificationResponder
from phoenix.agents.tool_steps import DocumentVerificationResponder, _trimmed
from phoenix.agents.verifier import VerificationRequest
from phoenix.security.prompt_injection import UntrustedContentOrigin
from tests.test_constrained_json import CapturingProvider, _binding
from tests.test_final_grounding import REQUEST, evidence_for, guard

PASS = json.dumps(
    {"checks": [{"criterion": "c", "passed": True, "evidence_summary": "e"}]}
)
# The live 2026-11-21 case: the file ends with a newline, the answer does not.
CONTENT = "Launch checklist.\nVenue: Room 4B\nStart time: 10:30\n"


def _request(candidate: str) -> VerificationRequest:
    return VerificationRequest(
        task_id="t",
        step_id="s1",
        subject_agent_id="document_analyst",
        objective="read the text of launch-checklist.txt",
        expected_output_schema="text",
        completion_rule="matches the file",
        candidate_output=candidate,
    )


def _levi_texts(provider: CapturingProvider) -> dict[str, str]:
    (sent,) = provider.requests
    prompt = sent.messages[-1].text
    data = json.loads(prompt[prompt.index("{") : prompt.rindex("}") + 1])
    return {item["content_id"]: item["text"] for item in data["items"]}


def test_trimmed_strips_surrounding_whitespace_only() -> None:
    origin = UntrustedContentOrigin.TOOL_OUTPUT
    item = ("tool_output", origin, "id", "content", "\n Venue: Room 4B\nEnd \n")
    assert _trimmed(item)[4] == "Venue: Room 4B\nEnd"
    assert _trimmed(item)[:4] == item[:4]


def test_whitespace_only_text_is_left_as_it_is() -> None:
    origin = UntrustedContentOrigin.MODEL_OUTPUT
    assert _trimmed(("candidate", origin, "c", "output", " \n"))[4] == " \n"


def test_document_verifier_sees_both_texts_trimmed(tmp_path: Path) -> None:
    provider = CapturingProvider(PASS)
    responder = DocumentVerificationResponder(
        _binding(provider),
        guard(),
        original_request=REQUEST,
        evidence=evidence_for(tmp_path, CONTENT),
    )
    asyncio.run(responder.verify(_request(CONTENT.rstrip("\n"))))
    texts = _levi_texts(provider)
    assert texts["tool_output"] == texts["candidate"] == CONTENT.strip()


def test_capability_verifier_sees_both_texts_trimmed(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        capability_steps, "_render", lambda result, path: ("content", CONTENT)
    )
    provider = CapturingProvider(PASS)
    evidence = SimpleNamespace(call_id="call-1", result=None, relative_path=None)
    responder = CapabilityVerificationResponder(
        _binding(provider),
        guard(),
        original_request=REQUEST,
        evidence=evidence,  # type: ignore[arg-type]
    )
    asyncio.run(responder.verify(_request(f"  {CONTENT}")))
    texts = _levi_texts(provider)
    assert texts["tool_output"] == texts["candidate"] == CONTENT.strip()


def test_control_verifier_sees_both_texts_trimmed() -> None:
    provider = CapturingProvider(PASS)
    evidence = SimpleNamespace(source_id="control-1", text=CONTENT)
    responder = ControlVerificationResponder(
        _binding(provider),
        guard(),
        original_request=REQUEST,
        evidence=evidence,  # type: ignore[arg-type]
    )
    asyncio.run(responder.verify(_request(CONTENT + "\n")))
    texts = _levi_texts(provider)
    assert texts["tool_output"] == texts["candidate"] == CONTENT.strip()
