"""The wake listener opens PHOENIX; the app then starts awake (no second "Phoenix")."""

import asyncio

import pytest

from phoenix.api.voice import health_probes
from phoenix.voice.engines.pipeline import VoicePipelineState
from phoenix.voice.startup import (
    STARTUP_ACKNOWLEDGEMENT,
    STARTUP_HEALTHY_RESPONSE,
    StartupCheckStatus,
    StartupSubsystem,
)
from tests.test_voice_pipeline import Rig, command


def test_started_by_the_listener_the_app_is_listening_without_a_wake_word(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("PHOENIX_WAKE_ON_START", "1")
    rig = Rig()
    rig.stt.texts.append("What is two plus two?")
    command(rig)  # a request with no wake phrase before it

    async def scenario() -> None:
        await rig.run_until(
            lambda: rig.pipeline.turn_count == 1 and rig.pipeline.wake_count == 0
        )

    asyncio.run(scenario())
    assert rig.pipeline.turn_count == 1 and rig.pipeline.wake_count == 0
    assert VoicePipelineState.LISTENING in rig.states


def test_opened_by_the_wake_phrase_it_introduces_itself(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("PHOENIX_WAKE_ON_START", "1")
    rig = Rig(ritual=True)

    async def scenario() -> None:
        await rig.run_until(rig.state_is(VoicePipelineState.LISTENING))

    asyncio.run(scenario())
    assert rig.tts.texts == [STARTUP_ACKNOWLEDGEMENT, STARTUP_HEALTHY_RESPONSE]
    assert rig.wake.calls == 0


def test_the_model_check_waits_for_ollama_to_start(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("PHOENIX_WAKE_ON_START", "1")
    answers = [False, False, True]

    class Health:
        async def database_ok(self) -> bool:
            return True

        async def providers_ok(self) -> bool:
            return answers.pop(0)

    async def no_wait(_: float) -> None: ...

    monkeypatch.setattr("phoenix.api.voice.asyncio.sleep", no_wait)
    probe = next(
        p
        for p in health_probes(Health(), None, None)  # type: ignore[arg-type]
        if p.subsystem is StartupSubsystem.MODEL_PROVIDER
    )
    assert asyncio.run(probe.check("s1")).status is StartupCheckStatus.HEALTHY


def test_without_the_signal_it_still_waits_for_the_wake_word(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("PHOENIX_WAKE_ON_START", raising=False)
    rig = Rig()
    command(rig)  # speech but no wake word: must be ignored

    async def scenario() -> None:
        await asyncio.sleep(0.3)

    asyncio.run(scenario())
    assert rig.pipeline.turn_count == 0
