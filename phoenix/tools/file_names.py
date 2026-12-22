"""Match a spoken or mistyped file name to a real one in the workspace folder.

Speech turns ``project-notes.txt`` into "projectnode.txt". Before a request is
planned, a file name in it that does not exist is replaced by the one file in
the workspace's top folder that is clearly meant, so the plan, the permission
request and the user's approval all show the real name. Two similar files are
asked about, never guessed. Names only: no file is opened or read here, and
reading the matched file still needs PermissionEngine.
"""

import re
from collections.abc import Iterable
from dataclasses import dataclass
from difflib import SequenceMatcher
from pathlib import Path

_EXTENSIONS = r"(?:txt|md|pdf|docx|csv|json)"
_NAME = re.compile(
    rf"(?<![\w\\/.:-])[\w-]+(?:\.[\w-]+)*?(?:\.| dot ){_EXTENSIONS}\b", re.IGNORECASE
)
# A request to make a file names one that should not exist yet.
_MAKES = re.compile(
    r"\b(?:create|write|save|make|generate|export|rename|called|named|new)\b",
    re.IGNORECASE,
)
MIN_RATIO = 0.8
CLEAR_LEAD = 0.08  # the best match must beat the next one by this much
MAX_FILES = 500


@dataclass(frozen=True)
class NamedFiles:
    text: str
    question: str | None = None  # set when two files match about equally


def _key(name: str) -> tuple[str, str]:
    stem, _, extension = name.lower().replace(" dot ", ".").rpartition(".")
    return re.sub(r"[^a-z0-9]", "", stem), extension


def names_a_file(text: str) -> bool:
    return _NAME.search(text) is not None and _MAKES.search(text) is None


def match_files(text: str, files: Iterable[str]) -> NamedFiles:
    """text with each clearly meant file name corrected, or a question."""
    known = list(files)
    if not names_a_file(text):
        return NamedFiles(text)
    exact = {name.lower() for name in known}
    question: str | None = None

    def correct(found: re.Match[str]) -> str:
        nonlocal question
        said = found.group(0)
        if said.lower() in exact:
            return said
        stem, extension = _key(said)
        scored = sorted(
            (
                (SequenceMatcher(None, stem, _key(name)[0]).ratio(), name)
                for name in known
                if _key(name)[1] == extension
            ),
            reverse=True,
        )
        close = [item for item in scored if item[0] >= MIN_RATIO]
        if not close:
            return said
        if len(close) > 1 and close[0][0] - close[1][0] < CLEAR_LEAD:
            question = (
                f"I found two similar files: {close[0][1]} and {close[1][1]}. "
                "Which one do you mean?"
            )
            return said
        return close[0][1]

    corrected = _NAME.sub(correct, text)
    return NamedFiles(text, question) if question else NamedFiles(corrected)


def match_workspace_files(text: str, root: str | None) -> NamedFiles:
    """match_files against the workspace's top folder; text unchanged on error."""
    if root is None or not names_a_file(text):
        return NamedFiles(text)
    names: list[str] = []
    try:
        for entry in Path(root).iterdir():
            if len(names) >= MAX_FILES:
                return NamedFiles(text)
            if entry.is_file() and not entry.is_symlink():
                names.append(entry.name)
    except OSError:
        return NamedFiles(text)
    return match_files(text, names)
