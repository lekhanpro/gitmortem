from gitmortem.diff_parser import parse_diff, summarize_diff_for_llm


def test_parse_diff_detects_rename_and_new_file() -> None:
    raw_diff = """diff --git a/src/old_name.py b/src/new_name.py
similarity index 93%
rename from src/old_name.py
rename to src/new_name.py
@@ -1,3 +1,3 @@
-old_value = True
+old_value = False
diff --git a/src/added.py b/src/added.py
new file mode 100644
@@ -0,0 +1,2 @@
+print("hello")
+print("world")
"""

    parsed = parse_diff(raw_diff)

    assert len(parsed) == 2
    assert parsed[0].is_renamed is True
    assert parsed[0].previous_filename == "src/old_name.py"
    assert parsed[0].filename == "src/new_name.py"
    assert parsed[1].is_new_file is True
    assert "status=renamed" in summarize_diff_for_llm(parsed)


def test_parse_diff_detects_deleted_file() -> None:
    raw_diff = """diff --git a/app/legacy.py b/app/legacy.py
deleted file mode 100644
@@ -1,2 +0,0 @@
-print("legacy")
-print("remove me")
"""

    parsed = parse_diff(raw_diff)

    assert len(parsed) == 1
    assert parsed[0].is_deleted_file is True
    assert parsed[0].filename == "app/legacy.py"


def test_parse_diff_keeps_content_that_looks_like_a_header() -> None:
    raw_diff = """diff --git a/query.sql b/query.sql
index 1111111..2222222 100644
--- a/query.sql
+++ b/query.sql
@@ -1,2 +1,2 @@
--- old comment
+++counter;
 select 1;
"""

    (parsed,) = parse_diff(raw_diff)

    assert parsed.deletions == ["-- old comment"]
    assert parsed.additions == ["++counter;"]


def test_summary_reports_real_totals_and_shortens_long_lines() -> None:
    added = "\n".join(["+" + "x" * 5000] * 120)
    raw_diff = f"diff --git a/app.min.js b/app.min.js\n@@ -0,0 +1,120 @@\n{added}\n"

    summary = summarize_diff_for_llm(parse_diff(raw_diff))

    assert "+120 lines, -0 lines" in summary
    assert len(summary) < 2000


def test_parse_diff_reads_quoted_and_spaced_paths() -> None:
    raw_diff = (
        'diff --git "a/tab\\there \\303\\251.py" "b/tab\\there \\303\\251.py"\n'
        "diff --git a/a b/c.py b/a b/c.py\n"
        "diff --git a/logo.png b/logo.png\n"
        "Binary files a/logo.png and b/logo.png differ\n"
    )

    parsed = parse_diff(raw_diff)

    assert [item.filename for item in parsed] == ["tab\there é.py", "a b/c.py", "logo.png"]
    assert [item.is_binary for item in parsed] == [False, False, True]
