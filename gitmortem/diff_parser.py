from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import PurePosixPath

MAX_STORED_LINES = 50
MAX_PREVIEW_LINES = 5
MAX_PREVIEW_CHARS = 200
MAX_SUMMARY_FILES = 50
C_ESCAPES = {
    "a": 7,
    "b": 8,
    "t": 9,
    "n": 10,
    "v": 11,
    "f": 12,
    "r": 13,
    '"': 34,
    "\\": 92,
}


@dataclass(frozen=True)
class FileDiff:
    filename: str
    extension: str
    additions: list[str]
    deletions: list[str]
    hunks: int
    is_new_file: bool
    is_deleted_file: bool
    is_renamed: bool
    previous_filename: str | None = None
    is_binary: bool = False
    # Real totals: `additions` and `deletions` only keep the first MAX_STORED_LINES lines.
    added_count: int = 0
    removed_count: int = 0


def parse_diff(raw_diff: str) -> list[FileDiff]:
    file_diffs: list[FileDiff] = []
    current: dict[str, object] | None = None

    # Not splitlines(): form feeds and similar characters inside a source line are content.
    for line in raw_diff.split("\n"):
        if line.startswith("diff --git "):
            if current is not None:
                file_diffs.append(_build_file_diff(current))
            current = _new_file_state(line)
            continue

        if current is None:
            continue

        if line.startswith("@@"):
            current["hunks"] = int(current["hunks"]) + 1
        elif current["hunks"]:
            # Inside a hunk the first character is the marker and the rest is file content,
            # so a removed SQL comment ("--- comment") is a deletion and not a header.
            if line.startswith("+"):
                _append_line(current, "additions", "added_count", line[1:])
            elif line.startswith("-"):
                _append_line(current, "deletions", "removed_count", line[1:])
        elif line.startswith("new file mode"):
            current["is_new_file"] = True
        elif line.startswith("deleted file mode"):
            current["is_deleted_file"] = True
        elif line.startswith("rename from "):
            current["is_renamed"] = True
            current["previous_filename"] = _unquote_path(line.removeprefix("rename from "))
        elif line.startswith("rename to "):
            current["is_renamed"] = True
            current["filename"] = _unquote_path(line.removeprefix("rename to "))
        elif line.startswith(("Binary files ", "GIT binary patch")):
            current["is_binary"] = True

    if current is not None:
        file_diffs.append(_build_file_diff(current))

    return file_diffs


def summarize_diff_for_llm(file_diffs: list[FileDiff]) -> str:
    if not file_diffs:
        return "No textual diff content found."

    lines: list[str] = []
    for file_diff in file_diffs[:MAX_SUMMARY_FILES]:
        status = _status_label(file_diff)
        lines.append(f"FILE: {file_diff.filename} ({file_diff.extension or 'no extension'})")
        lines.append(
            f"  status={status}, hunks={file_diff.hunks}, "
            f"+{file_diff.added_count} lines, -{file_diff.removed_count} lines"
        )
        if file_diff.previous_filename:
            lines.append(f"  PREVIOUS: {file_diff.previous_filename}")
        if file_diff.is_binary:
            lines.append("  NOTE: binary content changed")
        if file_diff.additions:
            lines.append(f"  ADDED: {_preview(file_diff.additions)}")
        if file_diff.deletions:
            lines.append(f"  REMOVED: {_preview(file_diff.deletions)}")
        lines.append("")
    if len(file_diffs) > MAX_SUMMARY_FILES:
        lines.append(f"... and {len(file_diffs) - MAX_SUMMARY_FILES} more file(s) not shown")
    return "\n".join(lines).strip()


def _preview(changed_lines: list[str]) -> str:
    return "; ".join(
        line if len(line) <= MAX_PREVIEW_CHARS else f"{line[:MAX_PREVIEW_CHARS]}..."
        for line in changed_lines[:MAX_PREVIEW_LINES]
    )


def _new_file_state(line: str) -> dict[str, object]:
    left, right = _header_paths(line.removeprefix("diff --git "))
    return {
        "filename": right,
        "fallback_filename": left,
        "additions": [],
        "deletions": [],
        "added_count": 0,
        "removed_count": 0,
        "hunks": 0,
        "is_new_file": False,
        "is_deleted_file": False,
        "is_renamed": False,
        "previous_filename": None,
        "is_binary": False,
    }


def _header_paths(header: str) -> tuple[str, str]:
    """Split 'a/<path> b/<path>'. Paths may contain spaces and may be C-quoted by git."""
    middle = len(header) // 2
    left, right = header[:middle], header[middle + 1 :]
    if left.startswith("a/") and right == f"b/{left[2:]}":
        return left[2:], right[2:]

    quoted = r'"(?:[^"\\]|\\.)*"'
    match = re.fullmatch(rf"({quoted}|a/.+?) ({quoted}|b/.+)", header)
    if not match:
        return "unknown", "unknown"
    return (
        _unquote_path(match.group(1)).removeprefix("a/"),
        _unquote_path(match.group(2)).removeprefix("b/"),
    )


def _unquote_path(path: str) -> str:
    if len(path) < 2 or not (path.startswith('"') and path.endswith('"')):
        return path

    def unescape(match: re.Match[bytes]) -> bytes:
        escape = match.group(1).decode()
        return bytes([C_ESCAPES[escape] if escape in C_ESCAPES else int(escape, 8) & 0xFF])

    raw = re.sub(rb'\\([0-7]{3}|[abtnvfr"\\])', unescape, path[1:-1].encode())
    return raw.decode("utf-8", "replace")


def _append_line(state: dict[str, object], bucket: str, counter: str, raw_line: str) -> None:
    state[counter] = int(state[counter]) + 1
    stored = state[bucket]
    if len(stored) < MAX_STORED_LINES:
        stored.append(raw_line.rstrip() or "<blank line>")


def _build_file_diff(state: dict[str, object]) -> FileDiff:
    filename = str(state["filename"])
    if bool(state["is_deleted_file"]):
        filename = str(state.get("previous_filename") or state.get("fallback_filename") or filename)

    extension = PurePosixPath(filename).suffix.lstrip(".")

    return FileDiff(
        filename=filename,
        extension=extension,
        additions=list(state["additions"]),
        deletions=list(state["deletions"]),
        hunks=int(state["hunks"]),
        is_new_file=bool(state["is_new_file"]),
        is_deleted_file=bool(state["is_deleted_file"]),
        is_renamed=bool(state["is_renamed"]),
        previous_filename=str(state["previous_filename"]) if state["previous_filename"] else None,
        is_binary=bool(state["is_binary"]),
        added_count=int(state["added_count"]),
        removed_count=int(state["removed_count"]),
    )


def _status_label(file_diff: FileDiff) -> str:
    if file_diff.is_renamed:
        return "renamed"
    if file_diff.is_new_file:
        return "new"
    if file_diff.is_deleted_file:
        return "deleted"
    return "modified"
