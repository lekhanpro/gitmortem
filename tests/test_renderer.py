from __future__ import annotations

from gitmortem.git_analyzer import CommitFact
from gitmortem.renderer import render_html, render_markdown, render_offline_markdown
from gitmortem.timeline import fallback_timeline


def _commit(message: str = "break it", timestamp: str = "2026-01-01T12:00:00+00:00") -> CommitFact:
    return CommitFact(
        hash="a" * 40,
        short_hash="a" * 8,
        author="A | B",
        timestamp=timestamp,
        message=message,
        files_changed=["app.py"],
        insertions=1,
        deletions=0,
        parent_hashes=[],
        repo_root="/repo",
    )


def _offline(commit: CommitFact) -> str:
    return render_offline_markdown(commit, "diff", "radius", fallback_timeline(commit, [commit]))


def test_html_report_neutralizes_untrusted_content() -> None:
    message = (
        "<script>alert(1)</script> [a](javascript:alert(1)) [b](&#106;avascript:alert(1)) "
        "![c](https://evil.example/x.png) [d](https://example.com)"
    )

    html = render_html(_offline(_commit(message)), "<title>")

    assert "<script" not in html
    assert "<img" not in html
    assert 'href="javascript' not in html
    assert 'href="&#106;' not in html
    assert '<a href="https://example.com">d</a>' in html
    assert "<title>&lt;title&gt;</title>" in html


def test_commit_message_cannot_change_the_report_structure() -> None:
    report = _offline(_commit("fix\n```\n# Fake heading\n\x1b[31mred\x07"))
    html = render_html(report, "report")

    assert html.count("<h1>") == 1
    assert "\x1b" not in report
    assert "| Author | A \\| B |" in report


def test_empty_commit_message() -> None:
    assert "(no commit message)" in _offline(_commit(""))


def test_model_output_with_missing_or_malformed_fields() -> None:
    report = render_markdown(
        commit_fact=_commit(),
        diff_summary="diff",
        root_cause={"root_cause": None, "contributing_factors": "one factor", "unknowns": [1]},
        timeline={"timeline": [{"time": "T+0"}, "not a record"]},
        checklist={
            "immediate_actions": [{"action": "Roll back"}],
            "prevention_items": [{"item": "Add a test", "type": None}],
            "severity": None,
        },
        blast_radius_text="radius",
    )

    assert "Unable to determine root cause." in report
    assert "- one factor" in report
    assert "| T+0 | unknown | `-` |" in report
    assert "- **[P?]** Roll back *(owner: unassigned)*" in report
    assert "- `OTHER` Add a test" in report


def test_timeline_labels_within_a_minute() -> None:
    target = _commit()
    nearby = [_commit(timestamp=f"2026-01-01T12:00:{second}+00:00") for second in ("00", "30")]
    nearby = [CommitFact(**{**vars(item), "hash": "b" * 40}) for item in nearby]

    labels = [entry["time"] for entry in fallback_timeline(target, nearby)["timeline"]]

    assert labels == ["+0m", "+30s"]
