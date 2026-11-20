"""PHX-147 (ADR-327): Trust mode's allow-list never widens the file tools."""

from collections.abc import Iterator
from pathlib import Path

import pytest
from pydantic import ValidationError

from phoenix.agents.mission_events import FAILURE_CODES
from phoenix.agents.runtime import MissionFailureCode, _failure_code
from phoenix.agents.tool_steps import (
    ToolStepOutsideWorkspace,
    ToolStepRejected,
    reject_outside_workspace,
    rejection_code,
)
from phoenix.security.trust import TRUST
from phoenix.tools.filesystem import FilesystemCall, FilesystemOperation


@pytest.fixture
def home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Path]:
    h = tmp_path / "me"
    (h / "Documents").mkdir(parents=True)
    monkeypatch.setenv("USERPROFILE", str(h))
    monkeypatch.setenv("HOME", str(h))
    TRUST.workspace_root = None
    TRUST.set(True)
    yield h
    TRUST.set(False)
    TRUST.workspace_root = None


def _outside(home: Path) -> list[str]:
    doc = home / "Documents" / "x.txt"
    return [
        str(doc),
        doc.as_posix(),
        "C:/Users/me/Documents/x.txt",
        "/etc/passwd",
        "//server/share/x.txt",
        "~/Documents/x.txt",
        "file:///C:/x.txt",
        "../x.txt",
        "docs/../../x.txt",
    ]


def test_trust_allows_the_path_but_the_file_tool_refuses_it(home: Path) -> None:
    doc = home / "Documents" / "x.txt"
    assert TRUST.path_allowed(str(doc))  # the permission layer is wide
    for path in _outside(home):
        if path.startswith("~"):  # a plain workspace folder named "~" is legal
            continue
        with pytest.raises(ValidationError):
            FilesystemCall(operation=FilesystemOperation.READ_TEXT, relative_path=path)


def test_mission_step_names_outside_workspace(home: Path) -> None:
    for path in _outside(home):
        with pytest.raises(ToolStepOutsideWorkspace) as caught:
            reject_outside_workspace(path)
        assert rejection_code(caught.value) == "outside_workspace"
        assert _failure_code(caught.value) is MissionFailureCode.OUTSIDE_WORKSPACE


@pytest.mark.parametrize(
    "path",
    ["notes/todo.txt", "a..b.txt", "docs/q3.pdf", ".", "~notes.txt", "~$doc.docx"],
)
def test_workspace_relative_paths_pass(path: str) -> None:
    reject_outside_workspace(path)


def test_other_rejections_keep_their_code() -> None:
    error = ToolStepRejected("Operation is not on the read-only allowlist")
    assert rejection_code(error) == "tool_rejected"
    assert _failure_code(error) is MissionFailureCode.TOOL_REJECTED
    assert "outside_workspace" in FAILURE_CODES
