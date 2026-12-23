"""``desktop.browser_window``: PHOENIX's own Edge window, a closed set of actions.

The tool drives one visible Microsoft Edge window that it starts itself, with a
fresh private profile. It can open YouTube, play, pause and resume a video,
open a tab, search Bing, close its current tab and close its window; nothing
else. It never attaches to, reads or closes the user's own browser, never
clicks, types or runs a page's instructions, and page text is never read back:
only whether a video is playing. Every URL comes from the fixed templates here.

This is not the ``browser.*`` family (P3/P4, headless, arbitrary public pages):
that one launches only the browser folders the owner recorded
(``verify_launch_browsers``). Here ``channel="msedge"`` starts the Edge that
Windows itself installed and updates, with its sandbox on, so there is no
downloaded browser folder to verify.

PermissionEngine decides every call (P1, one fixed scope) before Edge starts.
Playwright's sync API is bound to one thread, so all work runs on one worker.
"""

from __future__ import annotations

import contextlib
import random
import re
import threading
import time
from collections.abc import Callable, Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from enum import StrEnum
from typing import Any
from urllib.parse import quote_plus, urlsplit

from phoenix.security.permissions import (
    PermissionDecision,
    PermissionEngine,
    PermissionGrant,
    PermissionPolicy,
    PermissionRequest,
    PermissionStatus,
)
from phoenix.tools.registry import (
    ToolDefinition,
    ToolRegistry,
    ToolResultStatus,
    ToolRiskLevel,
)

BROWSER_WINDOW_TOOL_ID = "desktop.browser_window"
BROWSER_WINDOW_ACTION = "control_window"
BROWSER_WINDOW_RESOURCE = "phoenix-browser-window"

START_PAGE = "https://www.bing.com/"
_BING_SEARCH = "https://www.bing.com/search?q="
_YOUTUBE_HOME = "https://www.youtube.com/"
_YOUTUBE_SEARCH = "https://www.youtube.com/results?search_query="
_YOUTUBE_WATCH = _YOUTUBE_HOME + "watch?v="
PAGE_TIMEOUT_MS = 20_000
PLAY_WAIT_SECONDS = 12.0
RESULTS_WAIT_SECONDS = 15.0
# In a chain ("play music then stop the music") each result stays visible.
PLAY_HOLD_SECONDS = 8.0
STEP_HOLD_SECONDS = 2.0

_PAUSE = """() => { let n = 0;
  for (const m of document.querySelectorAll('video,audio'))
    if (!m.paused) { m.pause(); n++; }
  return n; }"""
_RESUME = """() => { const v = document.querySelector('video');
  if (!v) return false; v.play().catch(() => {}); return true; }"""
# The first videos of a YouTube results page (not its ads, Shorts or playlists).
_RESULTS = """() => [...new Set([...document.querySelectorAll(
    'ytd-video-renderer a#thumbnail, ytd-video-renderer a#video-title')]
  .map(a => new URLSearchParams(a.search).get('v')).filter(Boolean))].slice(0, 5)"""
_VIDEO_ID = re.compile(r"[A-Za-z0-9_-]{11}")
_TIME = """() => { const v = document.querySelector('video');
  return v && !v.paused ? v.currentTime : -1; }"""


class BrowserOp(StrEnum):
    OPEN_BROWSER = "open_browser"
    OPEN_YOUTUBE = "open_youtube"
    SEARCH_YOUTUBE = "search_youtube"
    PLAY = "play"
    PAUSE = "pause"
    RESUME = "resume"
    NEW_TAB = "new_tab"
    SEARCH = "search"
    CLOSE_TAB = "close_tab"
    CLOSE_BROWSER = "close_browser"


_LABELS = {
    BrowserOp.OPEN_BROWSER: "open the browser",
    BrowserOp.OPEN_YOUTUBE: "open YouTube",
    BrowserOp.SEARCH_YOUTUBE: "search YouTube",
    BrowserOp.PLAY: "play that",
    BrowserOp.PAUSE: "stop the music",
    BrowserOp.RESUME: "resume the music",
    BrowserOp.NEW_TAB: "open a new tab",
    BrowserOp.SEARCH: "search",
    BrowserOp.CLOSE_TAB: "close the tab",
    BrowserOp.CLOSE_BROWSER: "close the browser",
}


@dataclass(frozen=True)
class BrowserStep:
    op: BrowserOp
    query: str | None = None
    pick_random: bool = False  # PLAY: any of the top results, not the first


@dataclass(frozen=True)
class BrowserWindowResult:
    decision: PermissionDecision
    status: ToolResultStatus
    attempted: bool
    reply: str | None = None
    video_url: str | None = None


def browser_window_tool_definitions() -> tuple[ToolDefinition, ...]:
    return (
        ToolDefinition(
            tool_id=BROWSER_WINDOW_TOOL_ID,
            description=(
                "Control PHOENIX's own Edge window: open YouTube, play, pause or "
                "resume a video, open a tab, search Bing, close its tab or the "
                "window. Never the user's own browser."
            ),
            input_schema={
                "type": "object",
                "properties": {
                    "op": {"type": "string", "enum": [op.value for op in BrowserOp]},
                    "query": {"type": "string"},
                },
                "required": ["op"],
                "additionalProperties": False,
            },
            output_schema={
                "type": "object",
                "properties": {"status": {"type": "string"}},
            },
            risk_level=ToolRiskLevel.P1,
            permission_requirement="own_browser_window",
            timeout_seconds=120.0,
            cancellation_supported=False,
            audit_behavior="no mandatory durable audit",
            supported_platforms=("win32",),
            supported_environments=("local",),
        ),
    )


def launch_edge() -> tuple[Any, Any]:
    """(playwright, browser): the system Edge, visible, sandboxed, fresh profile."""
    from playwright.sync_api import sync_playwright

    runtime = sync_playwright().start()
    try:
        browser = runtime.chromium.launch(
            channel="msedge",
            headless=False,
            chromium_sandbox=True,
            args=["--start-maximized", "--autoplay-policy=no-user-gesture-required"],
        )
    except BaseException:
        runtime.stop()
        raise
    return runtime, browser


class BrowserWindowTool:
    """Asks PermissionEngine, then runs the steps in PHOENIX's own window."""

    def __init__(
        self,
        registry: ToolRegistry,
        policy: PermissionPolicy | None = None,
        launcher: Callable[[], tuple[Any, Any]] = launch_edge,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        registry.require(BROWSER_WINDOW_TOOL_ID)
        self._engine = PermissionEngine(registry, policy)
        self._launch = launcher
        self._sleep = sleep
        self._worker = ThreadPoolExecutor(1, thread_name_prefix="phoenix-browser")
        self._runtime: Any = None
        self._browser: Any = None
        self._context: Any = None
        self._active: Any = None
        self._media: Any = None
        self._halt = threading.Event()  # the newest run's; set by halt()
        self._running = self._halt  # worker thread: the run in progress
        self._started_video = False

    @property
    def window_open(self) -> bool:
        """Whether PHOENIX last left its window open (the user may have closed it)."""
        return self._context is not None

    def run(
        self,
        steps: Sequence[BrowserStep],
        request: PermissionRequest,
        grants: Sequence[PermissionGrant] = (),
    ) -> BrowserWindowResult:
        if not steps:
            raise ValueError("No browser steps")
        if (request.tool_id, request.action, request.resource) != (
            BROWSER_WINDOW_TOOL_ID,
            BROWSER_WINDOW_ACTION,
            BROWSER_WINDOW_RESOURCE,
        ):
            raise ValueError("Request is for another tool")
        decision = self._engine.evaluate(request, grants=grants)
        if decision.status != PermissionStatus.ALLOWED:
            return BrowserWindowResult(decision, ToolResultStatus.DENIED, False)
        self._halt = halt = threading.Event()  # an older, halted run stays halted
        return self._worker.submit(self._run, tuple(steps), decision, halt).result()

    def halt(self) -> None:
        """ "Phoenix, stop": skip the steps left and pause the music. Does not wait."""
        halt = self._halt
        halt.set()
        if self._context is not None:
            with contextlib.suppress(RuntimeError):  # already shut down
                self._worker.submit(self._quiet, halt)

    def close(self) -> None:
        """Backend shutdown: close PHOENIX's window and its driver."""
        stopping = self._worker.submit(self._shut)
        self._worker.shutdown(wait=False)
        with contextlib.suppress(TimeoutError):  # a page load may still be running
            stopping.result(timeout=15)

    # Everything below runs on the worker thread.

    def _run(
        self,
        steps: tuple[BrowserStep, ...],
        decision: PermissionDecision,
        halt: threading.Event,
    ) -> BrowserWindowResult:
        self._running, self._started_video = halt, False
        replies: list[str] = []
        video: str | None = None
        for index, step in enumerate(steps):
            if halt.is_set():
                break
            try:
                self._forget_if_closed()
                reply, opened = self._step(step)
            except Exception:  # Edge missing, page timeout, window closed mid-step
                if index == 0:
                    return BrowserWindowResult(decision, ToolResultStatus.FAILURE, True)
                replies.append(f"I couldn't {_LABELS[step.op]}, so I stopped there.")
                return BrowserWindowResult(
                    decision, ToolResultStatus.SUCCESS, True, " ".join(replies), video
                )
            replies.append(reply)
            video = opened or video
            if index + 1 < len(steps):
                self._hold(
                    PLAY_HOLD_SECONDS
                    if step.op == BrowserOp.PLAY
                    else STEP_HOLD_SECONDS
                )
        return BrowserWindowResult(
            decision, ToolResultStatus.SUCCESS, True, " ".join(replies), video
        )

    def _hold(self, seconds: float) -> None:
        for _ in range(int(seconds / 0.2)):
            if self._running.is_set():
                return
            self._sleep(0.2)

    def _quiet(self, halt: threading.Event) -> None:
        """Pause what plays. A video halted while loading starts a little later,
        so it is watched for a few seconds, unless a new command has come."""
        for _ in range(20 if self._started_video else 1):
            with contextlib.suppress(Exception):  # closed, or still loading
                self._forget_if_closed()
                if self._pause() == "Stopped the music.":
                    return
            if self._halt is not halt:
                return
            self._sleep(0.3)

    def _step(self, step: BrowserStep) -> tuple[str, str | None]:
        op, query = step.op, step.query or ""
        if op == BrowserOp.CLOSE_BROWSER:
            if self._context is None:
                return "No PHOENIX browser window is open. I left yours alone.", None
            self._shut()
            return "Closed the PHOENIX browser.", None
        if op == BrowserOp.CLOSE_TAB:
            return self._close_tab(), None
        if op == BrowserOp.PAUSE:
            return self._pause(), None
        if op == BrowserOp.RESUME:
            return self._resume(), None
        if op == BrowserOp.OPEN_BROWSER:
            self._go(START_PAGE, reuse=("www.bing.com",))
            return "Opened the PHOENIX browser.", None
        if op == BrowserOp.NEW_TAB:
            self._go(START_PAGE, reuse=())
            return "Opened a new tab.", None
        if op == BrowserOp.SEARCH:
            self._go(_BING_SEARCH + quote_plus(query, safe=""), ("www.bing.com",))
            return f"Searched for {query}.", None
        youtube = ("www.youtube.com", "www.bing.com")
        if op == BrowserOp.OPEN_YOUTUBE:
            self._go(_YOUTUBE_HOME, youtube)
            return "Opened YouTube.", None
        results = _YOUTUBE_SEARCH + quote_plus(query, safe="")
        if op == BrowserOp.SEARCH_YOUTUBE:
            self._go(results, youtube)
            return f"Opened YouTube search for {query}.", None
        videos = self._results(self._go(results, youtube))
        if self._running.is_set():
            return "Stopped.", None
        if not videos:
            return f"Opened YouTube search for {query}.", None
        video = random.choice(videos) if step.pick_random else videos[0]
        url = _YOUTUBE_WATCH + video
        self._started_video = True
        page = self._go(url, youtube)
        self._media = page
        if self._wait_playing(page):
            return f"Playing {query} on YouTube.", url
        return f"Opened {query} on YouTube, but it has not started playing.", url

    def _go(self, url: str, reuse: tuple[str, ...]) -> Any:
        """Open url in the current tab when it shows a ``reuse`` host, else a new
        tab, so a search never replaces the music."""
        if self._context is None:
            self._runtime, self._browser = self._launch()
            self._context = self._browser.new_context(no_viewport=True)
            self._context.set_default_timeout(PAGE_TIMEOUT_MS)
        page = self._active
        if page is None or urlsplit(page.url).hostname not in reuse:
            page = self._context.new_page()
        self._active = page
        page.bring_to_front()
        page.goto(url, wait_until="commit", timeout=PAGE_TIMEOUT_MS)
        return page

    def _results(self, page: Any) -> list[str]:
        """The video ids the results page shows, once it shows any."""
        deadline = time.monotonic() + RESULTS_WAIT_SECONDS
        while time.monotonic() < deadline and not self._running.is_set():
            with contextlib.suppress(Exception):  # the page is still loading
                found = page.evaluate(_RESULTS)
                videos = [v for v in found if _VIDEO_ID.fullmatch(str(v))]
                if videos:
                    return videos
            self._sleep(0.2)
        return []

    def _wait_playing(self, page: Any) -> bool:
        """True once the video's clock moves; starts it if the page did not."""
        first = -1.0
        deadline = time.monotonic() + PLAY_WAIT_SECONDS
        while time.monotonic() < deadline and not self._running.is_set():
            try:
                now = float(page.evaluate(_TIME))
                if now < 0:
                    page.evaluate(_RESUME)
            except Exception:  # the page is still loading
                now = -1.0
            if 0 <= first < now:
                return True
            first = now
            self._sleep(0.4)
        return False

    def _pause(self) -> str:
        paused = 0
        for page in self._pages():
            count = int(page.evaluate(_PAUSE))
            if count:
                self._media = page
            paused += count
        return "Stopped the music." if paused else "No music is playing in my browser."

    def _resume(self) -> str:
        page = self._media
        if page is None or not page.evaluate(_RESUME):
            return "There is no music to resume in my browser."
        self._active = page
        page.bring_to_front()
        return "Playing it again."

    def _close_tab(self) -> str:
        page = self._active
        if page is None:
            return "No PHOENIX browser tab is open."
        page.close()
        if self._media is page:
            self._media = None
        left = self._pages()
        self._active = left[-1] if left else None
        if self._active is None:
            self._shut()
            return "Closed the tab. It was the last one, so the browser closed too."
        self._active.bring_to_front()
        return "Closed the tab."

    def _pages(self) -> list[Any]:
        return [] if self._context is None else list(self._context.pages)

    def _forget_if_closed(self) -> None:
        """Drop tabs, or the whole window, that the user closed by hand."""
        if self._context is None:
            return
        live = []
        for page in self._pages():
            try:
                page.title()  # also lets Playwright see a closed window
                live.append(page)
            except Exception:
                if not page.is_closed():
                    live.append(page)
        if not live or not self._browser.is_connected():
            self._shut()
            return
        if self._active not in live:
            self._active = live[-1]
        if self._media not in live:
            self._media = None

    def _shut(self) -> None:
        browser, runtime = self._browser, self._runtime
        self._runtime = self._browser = self._context = None
        self._active = self._media = None
        for stop in (
            None if browser is None else browser.close,
            None if runtime is None else runtime.stop,
        ):
            if stop is not None:
                try:
                    stop()
                except Exception:
                    pass  # already gone
