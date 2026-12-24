from __future__ import annotations

import subprocess
import sys
from pathlib import Path

from typer.testing import CliRunner

from gitmortem.cli import app

runner = CliRunner()


def _git(repo: Path, *args: str) -> str:
    result = subprocess.run(
        ["git", *args],
        cwd=repo,
        check=True,
        text=True,
        capture_output=True,
    )
    return result.stdout.strip()


def test_cli_runs_in_offline_mode(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()

    _git(repo, "init")
    _git(repo, "config", "user.name", "CLI Tester")
    _git(repo, "config", "user.email", "cli@example.com")

    target = repo / "app.py"
    target.write_text("print('safe')\n", encoding="utf-8")
    _git(repo, "add", "app.py")
    _git(repo, "commit", "-m", "safe commit")

    target.write_text("print('unsafe')\n", encoding="utf-8")
    _git(repo, "add", "app.py")
    _git(repo, "commit", "-m", "break it")

    commit_hash = _git(repo, "rev-parse", "HEAD")

    result = runner.invoke(app, [commit_hash, "--repo", str(repo), "--no-llm"])

    assert result.exit_code == 0
    assert "Commit Report" in result.stdout
    assert "offline" in result.stdout


def test_html_output_implies_html(repo, tmp_path: Path) -> None:
    commit = repo.commit("break it", {"app.py": "a = 1\n"})
    target = tmp_path / "out" / "report.html"

    result = runner.invoke(
        app, [commit, "--repo", str(repo.path), "--no-llm", "--html-output", str(target)]
    )

    assert result.exit_code == 0
    assert "<h1>" in target.read_text(encoding="utf-8")


def test_errors_are_short_messages_on_stderr(repo, tmp_path: Path) -> None:
    commit = repo.commit("break it", {"app.py": "a = 1\n"})
    base = ["--repo", str(repo.path), "--no-llm"]
    same = str(tmp_path / "report.html")

    for args, message in [
        (["missing[/tag]", *base], "missing[/tag]"),
        ([commit, "--repo", str(tmp_path), "--no-llm"], "not a git repository"),
        ([commit, *base, "-o", str(tmp_path)], str(tmp_path)),
        ([commit, *base, "--html", "-o", same], "different output paths"),
        ([commit, "--repo", str(repo.path)], "Set GROQ_API_KEY"),
        ([commit, *base, "-o", "~no-such-user/report.md"], "home directory"),
    ]:
        result = runner.invoke(app, args)
        assert result.exit_code == 1
        assert isinstance(result.exception, SystemExit), args
        assert message in result.stderr


def test_module_entry_point_ignores_modules_in_the_analyzed_repository(tmp_path: Path) -> None:
    for name in ("git", "markdown", "typer"):
        (tmp_path / f"{name}.py").write_text("raise SystemExit('hijacked')\n", encoding="utf-8")

    result = subprocess.run(
        [sys.executable, "-m", "gitmortem", "--version"],
        cwd=tmp_path,
        text=True,
        capture_output=True,
    )

    assert result.returncode == 0, result.stderr
    assert result.stdout.startswith("gitmortem ")
