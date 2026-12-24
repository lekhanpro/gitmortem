from pathlib import Path

from gitmortem.blast_radius import blast_radius_summary, find_dependents


def test_find_dependents_for_python_and_typescript(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()

    package_dir = repo / "pkg"
    package_dir.mkdir()
    (package_dir / "__init__.py").write_text("", encoding="utf-8")
    (package_dir / "service.py").write_text("def run():\n    return 1\n", encoding="utf-8")
    (repo / "worker.py").write_text("from pkg.service import run\n", encoding="utf-8")

    web_dir = repo / "web"
    web_dir.mkdir()
    (web_dir / "api.ts").write_text("export const api = 1;\n", encoding="utf-8")
    (web_dir / "page.ts").write_text("import { api } from './api'\n", encoding="utf-8")

    dependents = find_dependents(str(repo), ["pkg/service.py", "web/api.ts"])
    summary = blast_radius_summary(dependents)

    assert dependents["pkg/service.py"] == ["worker.py"]
    assert dependents["web/api.ts"] == ["web/page.ts"]
    assert "Total files potentially affected: 2" in summary


def _dependents(root: Path, files: dict[str, str], changed: str) -> list[str]:
    for name, content in files.items():
        target = root / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8")
    return find_dependents(str(root), [changed])[changed]


def test_python_import_forms(tmp_path: Path) -> None:
    files = {
        "src/pkg/__init__.py": "",
        "src/pkg/config.py": "",
        "src/pkg/sibling.py": "from . import config\n",
        "src/pkg/sub/deep.py": "from ..config import (\n    A,\n    B,\n)\n",
        "tests/test_config.py": "from pkg import config\n",
        "scripts/run.py": "import os, pkg.config as cfg  # comment\n",
        "scripts/other.py": "import config\nimport other.config\n",
        "web/app.js": "import config from 'config'\n",
    }

    assert _dependents(tmp_path, files, "src/pkg/config.py") == [
        "scripts/run.py",
        "src/pkg/sibling.py",
        "src/pkg/sub/deep.py",
        "tests/test_config.py",
    ]


def test_standard_library_submodule_does_not_match_a_local_file(tmp_path: Path) -> None:
    files = {"path.py": "", "main.py": "import os.path\n"}

    assert _dependents(tmp_path, files, "path.py") == []


def test_javascript_relative_imports_resolve_to_one_file(tmp_path: Path) -> None:
    files = {
        "src/api.ts": "",
        "src/other/api.ts": "",
        "src/page.ts": "import './api'\n",
        "src/lazy.tsx": "const api = await import('./api.js')\n",
        "src/alias.ts": "export { api } from '@/api'\n",
        "src/other/page.ts": "import { api } from './api'\n",
        "node_modules/dep/api.js": "",
        "node_modules/dep/main.js": "require('../../src/api')\n",
    }

    assert _dependents(tmp_path, files, "src/api.ts") == [
        "src/alias.ts",
        "src/lazy.tsx",
        "src/page.ts",
    ]


def test_go_and_java_imports(tmp_path: Path) -> None:
    files = {
        "go.mod": "module example.com/app\n",
        "internal/util/strings.go": "package util\n",
        "main.go": 'package main\n\nimport (\n\t"fmt"\n\tu "example.com/app/internal/util"\n)\n',
        "text.go": 'package main\n\nvar path = "example.com/app/internal/util"\n',
        "src/main/java/com/acme/Util.java": "",
        "src/main/java/com/acme/web/Page.java": "import static com.acme.Util.join;\n",
        "src/main/java/com/acme/web/All.java": "import com.acme.*;\n",
        "src/main/java/com/acme/web/Else.java": "import org.other.Util;\n",
    }

    assert _dependents(tmp_path, files, "internal/util/strings.go") == ["main.go"]
    assert _dependents(tmp_path, files, "src/main/java/com/acme/Util.java") == [
        "src/main/java/com/acme/web/All.java",
        "src/main/java/com/acme/web/Page.java",
    ]


def test_summary_counts_each_affected_file_once() -> None:
    summary = blast_radius_summary({"a.py": ["main.py"], "b.py": ["main.py"], "c.py": []})

    assert "Total files potentially affected: 1" in summary


def test_symlink_that_leaves_the_repository(repo) -> None:
    (repo.path / "hosts.py").symlink_to("/etc/hosts")
    repo.commit("add link", {"main.py": "import hosts\n"})

    assert find_dependents(str(repo.path), ["hosts.py"]) == {"hosts.py": ["main.py"]}


def test_git_ignored_files_are_not_scanned(repo) -> None:
    files = {".gitignore": "env/\n", "app.py": "", "env/tool.py": "import app\n"}
    repo.commit("base", files)

    assert find_dependents(str(repo.path), ["app.py"]) == {"app.py": []}
