"""Spoken file names are matched to real workspace files, or asked about."""

from pathlib import Path

import pytest

from phoenix.tools.file_names import match_files, match_workspace_files

FILES = ("launch-checklist.txt", "project-notes.txt", "tomato-soup.txt")


@pytest.mark.parametrize(
    ("said", "real"),
    [
        ("projectnode.txt", "project-notes.txt"),
        ("project-node.txt", "project-notes.txt"),
        ("projectnotes dot txt", "project-notes.txt"),
        ("launchchecklist.txt", "launch-checklist.txt"),
        ("Project-Notes.txt", "Project-Notes.txt"),
    ],
)
def test_a_clear_match_is_corrected(said: str, real: str) -> None:
    ask = "What is the project code name in {}? Reply with only the code name."
    named = match_files(ask.format(said), FILES)
    assert named.text == ask.format(real) and named.question is None


@pytest.mark.parametrize(
    "text",
    [
        "read budget.txt",  # nothing like it: the normal error stays
        "read project-notes.pdf",  # another file type
        "create projectnode.txt with the word hi",
        "open C:/secret/projectnode.txt",
        "read ../projectnode.txt",
        "what is a text file",
    ],
)
def test_anything_else_is_left_alone(text: str) -> None:
    named = match_files(text, FILES)
    assert named.text == text and named.question is None


def test_two_similar_files_are_asked_about() -> None:
    named = match_files("read report1.txt", ("report2.txt", "report3.txt"))
    assert named.text == "read report1.txt"
    assert named.question is not None
    assert "report2.txt" in named.question and "report3.txt" in named.question


def test_only_the_top_folder_is_listed(tmp_path: Path) -> None:
    (tmp_path / "sub").mkdir()
    (tmp_path / "sub" / "project-notes.txt").write_text("x")
    text = "read projectnode.txt"
    assert match_workspace_files(text, str(tmp_path)).text == text
    (tmp_path / "project-notes.txt").write_text("x")
    assert match_workspace_files(text, str(tmp_path)).text == "read project-notes.txt"
    assert match_workspace_files(text, None).text == text
    assert match_workspace_files(text, str(tmp_path / "gone")).text == text
