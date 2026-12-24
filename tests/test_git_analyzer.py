from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from gitmortem.diff_parser import parse_diff
from gitmortem.git_analyzer import (
    GitAnalyzerError,
    extract_commit,
    get_raw_diff,
    get_surrounding_commits,
)


def _git(repo: Path, *args: str) -> str:
    result = subprocess.run(
        ["git", *args],
        cwd=repo,
        check=True,
        text=True,
        capture_output=True,
    )
    return result.stdout.strip()


def test_extract_commit_and_surrounding_history(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()

    _git(repo, "init")
    _git(repo, "config", "user.name", "Test User")
    _git(repo, "config", "user.email", "test@example.com")

    first_file = repo / "service.py"
    first_file.write_text("print('ok')\n", encoding="utf-8")
    _git(repo, "add", "service.py")
    _git(repo, "commit", "-m", "initial commit")

    first_commit = _git(repo, "rev-parse", "HEAD")

    first_file.write_text("print('broken')\nprint('boom')\n", encoding="utf-8")
    _git(repo, "add", "service.py")
    _git(repo, "commit", "-m", "break production")

    second_commit = _git(repo, "rev-parse", "HEAD")

    fact = extract_commit(str(repo), second_commit)
    history = get_surrounding_commits(str(repo), second_commit, window=1)
    raw_diff = get_raw_diff(str(repo), second_commit)

    assert fact.short_hash == second_commit[:8]
    assert fact.insertions >= 1
    assert fact.deletions >= 1
    assert fact.files_changed == ["service.py"]
    assert first_commit[:8] in {item.short_hash for item in history}
    assert "print('boom')" in raw_diff


def test_unusual_file_names_and_encodings(repo) -> None:
    name = "caf\u00e9 menu.py"
    repo.commit("base", {name: "a = 1\n"})
    commit = repo.commit("change", {name: b"a = '\xe9'\n", "logo.bin": b"\x00\x01"})

    fact = extract_commit(str(repo.path), commit)
    raw_diff = get_raw_diff(str(repo.path), commit)

    assert fact.files_changed == [name, "logo.bin"]
    assert (fact.insertions, fact.deletions) == (1, 1)
    assert [item.filename for item in parse_diff(raw_diff)] == [name, "logo.bin"]
    raw_diff.encode("utf-8")


def test_diff_ignores_user_diff_settings(repo) -> None:
    repo.commit("base", {"app.py": "a = 1\n"})
    commit = repo.commit("change", {"app.py": "a = 2\n"})
    repo.git("config", "diff.noprefix", "true")
    repo.git("config", "diff.external", "false")
    repo.git("config", "color.ui", "always")

    (parsed,) = parse_diff(get_raw_diff(str(repo.path), commit))

    assert (parsed.filename, parsed.additions, parsed.deletions) == ("app.py", ["a = 2"], ["a = 1"])


def test_history_leaves_out_stashes_and_includes_detached_commits(repo) -> None:
    first = repo.commit("first", {"app.py": "a = 1\n"})
    (repo.path / "app.py").write_text("a = 2\n", encoding="utf-8")
    repo.git("stash")
    repo.git("checkout", "--detach")
    detached = repo.commit("detached", {"app.py": "a = 3\n"})
    repo.git("checkout", "main")

    history = get_surrounding_commits(str(repo.path), detached)

    assert [item.hash for item in history] == [first, detached]


def test_shallow_clone(repo, tmp_path: Path) -> None:
    for number in range(3):
        repo.commit(f"commit {number}", {"app.py": f"a = {number}\n"})
    shallow = tmp_path / "shallow"
    repo.git("clone", "--depth", "2", repo.path.as_uri(), str(shallow))

    history = get_surrounding_commits(str(shallow), "HEAD")

    assert [item.message for item in history] == ["commit 2"]
    with pytest.raises(GitAnalyzerError, match="shallow clone"):
        extract_commit(str(shallow), "HEAD~1")
