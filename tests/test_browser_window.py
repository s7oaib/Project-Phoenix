"""PHOENIX's own browser window: the phrases, the permission and the steps.

No test starts a browser: a fake Playwright stands in for Edge.
"""

import asyncio
from datetime import UTC, datetime
from typing import Any
from uuid import uuid4

import pytest

from phoenix.agents.quick_commands import (
    QUICK_SCOPES,
    QuickCommandRunner,
    QuickKind,
    match_browser_steps,
)
from phoenix.security.permissions import (
    GrantDuration,
    PermissionGrant,
    PermissionStatus,
)
from phoenix.tools.browser_window import (
    BROWSER_WINDOW_TOOL_ID,
    BrowserOp,
    BrowserWindowTool,
    browser_window_tool_definitions,
)
from phoenix.tools.open_app import OpenAppTool, open_app_tool_definitions
from phoenix.tools.open_link import OpenLinkTool, open_link_tool_definitions
from phoenix.tools.registry import ToolRegistry, ToolRiskLevel

O = BrowserOp  # noqa: E741
WATCH = "https://www.youtube.com/watch?v=abcdefghijk"
CHAIN = (
    "open youtube play some music then stop the music and open new tab and "
    "search python language and then close that tab then close the browser"
)


def ops(text: str, window_open: bool = False) -> list[BrowserOp]:
    return [step.op for step in match_browser_steps(text, window_open)]


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("Open YouTube.", [O.OPEN_YOUTUBE]),
        ("Phoenix, open the browser", [O.OPEN_BROWSER]),
        ("Play some music.", [O.PLAY]),
        ("open youtube and play believer", [O.PLAY]),
        ("Stop the music.", [O.PAUSE]),
        ("pause the video please", [O.PAUSE]),
        ("resume the music", [O.RESUME]),
        ("Play.", [O.RESUME]),
        ("Open a new tab.", [O.NEW_TAB]),
        ("Close that tab.", [O.CLOSE_TAB]),
        ("Close the browser.", [O.CLOSE_BROWSER]),
        ("search cats in a new tab", [O.SEARCH]),
        ("open a new tab and search for rock and roll", [O.NEW_TAB, O.SEARCH]),
        ("Stop the music, open a new tab", [O.PAUSE, O.NEW_TAB]),
        ("stop the music open a new tab", [O.PAUSE, O.NEW_TAB]),
    ],
)
def test_phrases(text: str, expected: list[BrowserOp]) -> None:
    assert ops(text) == expected


def test_the_whole_chain() -> None:
    assert ops(CHAIN) == [
        *(O.PLAY, O.PAUSE, O.NEW_TAB, O.SEARCH, O.CLOSE_TAB, O.CLOSE_BROWSER)
    ]
    steps = match_browser_steps(CHAIN, False)
    assert [s.query for s in steps if s.op == O.SEARCH] == ["python language"]


@pytest.mark.parametrize(
    "text",
    [
        "Search the web: in which year was Python first released? Cite sources.",
        "search my documents for the launch date",
        "what is a browser tab",
        "close the deal",
        "open notepad",
        "stop",
        "open a new tab and search https://evil.example/x",
        "open youtube and delete my files",
        "play chess with me and close the browser",
        "",
    ],
)
def test_other_requests_are_left_alone(text: str) -> None:
    assert match_browser_steps(text, True) == ()


def test_bare_search_needs_the_window_or_a_chain() -> None:
    assert ops("search python language") == []
    assert ops("search python language", window_open=True) == [O.SEARCH]


def test_short_commands_need_the_window() -> None:
    for text, op in (
        ("play believer", O.PLAY),
        ("play me some arijit singh", O.PLAY),
        ("stop it", O.PAUSE),
        ("close youtube", O.CLOSE_TAB),
    ):
        assert ops(text) == [], text
        assert ops(text, window_open=True) == [op], text
    for text in ("play chess with me", "play my notes", "play a game"):
        assert ops(text, window_open=True) == [], text


class FakePage:
    def __init__(self, context: "FakeContext") -> None:
        self.context, self.url, self.closed = context, "about:blank", False
        self.playing, self.clock = False, 0.0

    def goto(self, url: str, **_: object) -> None:
        if self.context.fail:
            raise RuntimeError("timeout")
        self.url, self.playing = url, "watch?v=" in url

    def evaluate(self, script: str) -> Any:
        if "ytd-video-renderer" in script:
            return self.context.videos if "search_query=" in self.url else []
        if "pause()" in script:
            was, self.playing = self.playing, False
            return int(was)
        if "play()" in script:
            self.playing = "watch?v=" in self.url
            return self.playing
        self.clock += 1
        return self.clock if self.playing else -1

    def title(self) -> str:
        if self.closed:
            raise RuntimeError("closed")
        return ""

    def is_closed(self) -> bool:
        return self.closed

    def bring_to_front(self) -> None: ...

    def close(self) -> None:
        self.closed = True
        self.context.pages.remove(self)


class FakeContext:
    def __init__(self) -> None:
        self.pages: list[FakePage] = []
        self.fail = False
        self.videos = [WATCH.removeprefix("https://www.youtube.com/watch?v=")]

    def set_default_timeout(self, _: int) -> None: ...

    def new_page(self) -> FakePage:
        self.pages.append(FakePage(self))
        return self.pages[-1]


class FakeEdge:
    def __init__(self) -> None:
        self.launches, self.connected = 0, False
        self.context = FakeContext()

    def launch(self) -> tuple[Any, Any]:
        self.launches += 1
        self.connected, self.context = True, FakeContext()
        return self, self

    def new_context(self, **_: object) -> FakeContext:
        return self.context

    def is_connected(self) -> bool:
        return self.connected

    def close(self) -> None:
        self.connected = False

    def stop(self) -> None: ...


def grant() -> PermissionGrant:
    action, resource, reason = QUICK_SCOPES[BROWSER_WINDOW_TOOL_ID]
    return PermissionGrant(
        grant_id=str(uuid4()),
        actor_id="phoenix",
        tool_id=BROWSER_WINDOW_TOOL_ID,
        action=action,
        resource=resource,
        reason=reason,
        risk_level=ToolRiskLevel.P1,
        duration=GrantDuration.SESSION,
        session_id="s",
        user_decision="approved",
        issued_at=datetime.now(UTC),
    )


class Fixture:
    def __init__(self) -> None:
        self.edge = FakeEdge()
        tools = ToolRegistry(
            (
                *open_link_tool_definitions(),
                *open_app_tool_definitions(),
                *browser_window_tool_definitions(),
            )
        )
        self.tool = BrowserWindowTool(
            tools,
            launcher=self.edge.launch,
            sleep=lambda _: None,
        )
        self.links: list[str] = []
        self.runner = QuickCommandRunner(
            OpenLinkTool(tools, launcher=self.links.append),
            OpenAppTool(tools),
            browser=self.tool,
        )

    def say(self, text: str, granted: bool = True) -> Any:
        command = self.runner.match(text)
        assert command is not None and command.kind == QuickKind.BROWSER_WINDOW
        return asyncio.run(
            self.runner.run(
                "m1", command, (grant(),) if granted else (), session_id="s"
            )
        )

    @property
    def tabs(self) -> list[str]:
        return [page.url for page in self.edge.context.pages]


def test_nothing_starts_without_permission() -> None:
    fx = Fixture()
    outcome = fx.say("open youtube", granted=False)
    assert outcome.pending is not None and outcome.answer is None
    assert outcome.record.decision_status == PermissionStatus.APPROVAL_REQUIRED
    assert fx.edge.launches == 0


def test_one_at_a_time() -> None:
    fx = Fixture()
    assert fx.say("open youtube").answer == "Opened YouTube."
    played = fx.say("play believer on youtube")
    assert played.answer == "Playing believer on YouTube."
    assert played.video_id == "abcdefghijk"
    assert fx.tabs == [WATCH]
    assert fx.say("stop the music").answer == "Stopped the music."
    assert fx.say("stop the music").answer.startswith("No music")
    assert fx.say("resume the music").answer == "Playing it again."
    fx.say("open a new tab")
    fx.say("search python language")
    assert fx.tabs == [WATCH, "https://www.bing.com/search?q=python+language"]
    assert fx.say("close that tab").answer == "Closed the tab."
    assert fx.tabs == [WATCH]
    assert fx.say("close the browser").answer == "Closed the PHOENIX browser."
    assert not fx.edge.connected and not fx.tool.window_open
    assert "left yours alone" in fx.say("close the browser").answer
    assert fx.edge.launches == 1 and fx.links == []


def test_the_chain_runs_under_one_grant() -> None:
    fx = Fixture()
    outcome = fx.say(CHAIN)
    assert outcome.record.verified and not fx.edge.connected
    assert "Stopped the music." in outcome.answer
    assert outcome.answer.endswith("Closed the PHOENIX browser.")


def test_a_search_does_not_replace_the_music() -> None:
    fx = Fixture()
    fx.say("play believer on youtube")
    fx.say("search python")
    assert fx.tabs[0] == WATCH and len(fx.tabs) == 2


def test_a_window_the_user_closed_is_reopened() -> None:
    fx = Fixture()
    fx.say("open youtube")
    fx.edge.context.pages.clear()
    fx.edge.connected = False
    assert fx.say("open youtube").answer == "Opened YouTube."
    assert fx.edge.launches == 2


def test_closing_the_last_tab_says_so() -> None:
    fx = Fixture()
    fx.say("open youtube")
    assert "last one" in fx.say("close the tab").answer
    assert not fx.tool.window_open


def test_no_video_found_opens_the_results(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("phoenix.tools.browser_window.RESULTS_WAIT_SECONDS", 0.05)
    fx = Fixture()
    fx.say("open youtube")
    fx.edge.context.videos = ["not a video id"]
    assert "search for believer" in fx.say("play believer on youtube").answer


def test_a_failed_page_is_reported() -> None:
    fx = Fixture()
    fx.say("open youtube")
    fx.edge.context.fail = True
    outcome = fx.say("open a new tab")
    assert outcome.answer is None and not outcome.record.verified
    outcome = fx.say("stop the music then open a new tab")
    assert "couldn't open a new tab" in outcome.answer


def test_stop_skips_the_steps_left() -> None:
    box = Fixture()

    def stop(_: float) -> None:  # said during the first pause
        box.tool._sleep = lambda _: None  # once: halt() pauses too, on the worker
        box.tool.halt()

    box.tool._sleep = stop
    box.say("open youtube and open a new tab and search for cats")
    assert not any("search" in tab for tab in box.tabs)


def test_a_new_command_runs_after_stop() -> None:
    box = Fixture()
    box.say("open youtube")
    box.tool.halt()
    assert box.say("open a new tab").answer == "Opened a new tab."
