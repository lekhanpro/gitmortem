"""Heuristic search for files that import the files a commit changed.

The scan reads the current working tree, not the tree at the analyzed commit.
"""

from __future__ import annotations

import os
import posixpath
import re
from collections import defaultdict
from collections.abc import Iterator
from pathlib import Path, PurePosixPath

import git

LANGUAGE_BY_EXTENSION = {
    "py": "python",
    "pyi": "python",
    "js": "javascript",
    "jsx": "javascript",
    "mjs": "javascript",
    "cjs": "javascript",
    "ts": "javascript",
    "tsx": "javascript",
    "java": "java",
    "go": "go",
}
# Only used when git cannot list the files for us.
IGNORED_DIRECTORIES = {"node_modules", "venv", "__pycache__", "build", "dist", "vendor"}
SOURCE_ROOTS = {"src", "lib", "python"}
MAX_SOURCE_BYTES = 1_000_000

PY_IMPORT = re.compile(r"^[ \t]*import[ \t]+([^\n#;]+)", re.MULTILINE)
PY_FROM = re.compile(
    r"^[ \t]*from[ \t]+(\.*)([\w.]*)[ \t]+import[ \t]+(\([^)]*\)|[^\n#;]+)", re.MULTILINE
)
JS_IMPORT = re.compile(r"""(?:\bfrom\s*|\bimport\s*\(?\s*|\brequire\s*\(\s*)['"]([^'"\n]+)['"]""")
JAVA_IMPORT = re.compile(r"^\s*import\s+(?:static\s+)?([\w.]+)(\.\*)?\s*;", re.MULTILINE)
GO_IMPORT = re.compile(r"^import\s+(?:\(([^)]*)\)|([^\n(]+))", re.MULTILINE)
GO_MODULE = re.compile(r"^module\s+(\S+)", re.MULTILINE)


def find_dependents(repo_path: str, changed_files: list[str]) -> dict[str, list[str]]:
    repo_root = Path(repo_path).resolve()
    dependents: dict[str, set[str]] = {changed: set() for changed in changed_files}
    index = _ChangedFileIndex(repo_root, changed_files)

    for relative_source in _source_files(repo_root):
        source_file = repo_root / relative_source
        try:
            if source_file.is_symlink() or source_file.stat().st_size > MAX_SOURCE_BYTES:
                continue
            content = source_file.read_text(encoding="utf-8", errors="ignore")
        except OSError:
            continue

        for changed in index.imported_by(relative_source, content):
            if changed != relative_source:
                dependents[changed].add(relative_source)

    return {changed: sorted(sources) for changed, sources in dependents.items()}


def blast_radius_summary(dependents: dict[str, list[str]]) -> str:
    affected = {source for sources in dependents.values() for source in sources}
    if not affected:
        return "No cross-file dependencies detected."

    # The blank line makes Markdown treat the entries below as a list.
    lines = [f"Total files potentially affected: {len(affected)}", ""]
    for changed_file, imported_by in dependents.items():
        if not imported_by:
            continue
        # Backticks keep Markdown from reading __init__.py as bold text.
        preview = ", ".join(f"`{name}`" for name in imported_by[:5])
        suffix = "..." if len(imported_by) > 5 else ""
        lines.append(
            f"- `{changed_file}` -> imported by {len(imported_by)} file(s): {preview}{suffix}"
        )
    return "\n".join(lines)


def _source_files(repo_root: Path) -> list[str]:
    """List source files relative to the root, leaving out whatever git ignores."""
    try:
        listing = git.Git(repo_root).ls_files("-z", "--cached", "--others", "--exclude-standard")
        names = {name for name in listing.split("\0") if name}
    except git.GitError:
        names = set(_walk(repo_root))
    return sorted(name for name in names if _language(name))


def _walk(repo_root: Path) -> Iterator[str]:
    for directory, subdirectories, files in os.walk(repo_root):
        subdirectories[:] = [
            name
            for name in subdirectories
            if name not in IGNORED_DIRECTORIES and not name.startswith(".")
        ]
        for name in files:
            yield (Path(directory) / name).relative_to(repo_root).as_posix()


def _language(path: str) -> str | None:
    return LANGUAGE_BY_EXTENSION.get(PurePosixPath(path).suffix.lstrip("."))


class _ChangedFileIndex:
    """Looks up changed files by the names that source files use to import them."""

    def __init__(self, repo_root: Path, changed_files: list[str]) -> None:
        self.repo_root = repo_root
        self.paths = set(changed_files)
        # (language, trailing path segments of the module) -> changed files
        self.by_suffix: dict[tuple[str, tuple[str, ...]], set[str]] = defaultdict(set)
        self.javascript: dict[str, set[str]] = defaultdict(set)
        self.go_packages: dict[str, set[str]] = defaultdict(set)

        for changed in changed_files:
            path = PurePosixPath(changed)
            language = _language(changed)
            if language == "python":
                module = path.parent if path.stem == "__init__" else path.with_suffix("")
                self._add_suffixes(language, module, changed)
            elif language == "java":
                self._add_suffixes(language, path.with_suffix(""), changed)
                self._add_suffixes("java package", path.parent, changed)
            elif language == "javascript":
                module_path = _javascript_module(changed)
                self.javascript[module_path].add(changed)
                self._add_suffixes(language, PurePosixPath(module_path), changed)
            elif language == "go" and not path.name.endswith("_test.go"):
                self.go_packages[self._go_import_path(path.parent)].add(changed)

    def imported_by(self, source: str, content: str) -> set[str]:
        lookup = {
            "python": self._python,
            "javascript": self._javascript,
            "java": self._java,
            "go": self._go,
        }[_language(source)]
        return lookup(PurePosixPath(source).parent, content)

    def _add_suffixes(self, language: str, module: PurePosixPath, changed: str) -> None:
        for start in range(len(module.parts)):
            self.by_suffix[language, module.parts[start:]].add(changed)

    def _python(self, directory: PurePosixPath, content: str) -> set[str]:
        found: set[str] = set()
        for match in PY_IMPORT.finditer(content):
            for clause in match.group(1).split(","):
                name = clause.split()[0] if clause.split() else ""
                found |= self._python_module(directory, name)

        for match in PY_FROM.finditer(content):
            dots, module, names = match.groups()
            # "from pkg import name" may load pkg/name.py as well as pkg/__init__.py.
            imported = [
                clause.split()[0]
                for line in names.strip("()").splitlines()
                for clause in line.split("#")[0].split(",")
                if clause.split()
            ]
            targets = [module, *(f"{module}.{name}".strip(".") for name in imported)]
            for target in targets:
                if dots:
                    found |= self._python_relative(directory, len(dots) - 1, target)
                else:
                    found |= self._python_module(directory, target)
        return found

    def _python_relative(self, directory: PurePosixPath, up: int, target: str) -> set[str]:
        if up > len(directory.parts):
            return set()
        package = directory.parts[: len(directory.parts) - up]
        module = (*package, *(part for part in target.split(".") if part))
        return {
            changed
            for changed in self.by_suffix.get(("python", module), ())
            if _python_root(changed, module) == ()
        }

    def _python_module(self, directory: PurePosixPath, target: str) -> set[str]:
        module = tuple(target.split("."))
        found = set()
        for changed in self.by_suffix.get(("python", module), ()):
            # Whatever precedes the module name must be plausible as a sys.path entry.
            root = _python_root(changed, module)
            if (
                directory.parts[: len(root)] == root
                or root[-1] in SOURCE_ROOTS
                or (len(module) > 1 and not self.repo_root.joinpath(*root, "__init__.py").exists())
            ):
                found.add(changed)
        return found

    def _javascript(self, directory: PurePosixPath, content: str) -> set[str]:
        found: set[str] = set()
        for match in JS_IMPORT.finditer(content):
            target = match.group(1).split("?")[0]
            if target.startswith("."):
                resolved = posixpath.normpath(posixpath.join(directory.as_posix(), target))
                # The exact path covers assets such as "./styles.css".
                if resolved in self.paths:
                    found.add(resolved)
                else:
                    found |= self.javascript.get(_javascript_module(resolved), set())
                continue

            # "@/lib/api" and "~/lib/api" are aliases for a source directory. A bare name is a
            # package unless it is the full path of the file.
            alias = re.match(r"[@~#]/", target)
            module = _javascript_module(target[2:] if alias else target)
            if alias or "/" in module:
                parts = PurePosixPath(module).parts
                found |= self.by_suffix.get(("javascript", parts), set())
            else:
                found |= self.javascript.get(module, set())
        return found

    def _java(self, directory: PurePosixPath, content: str) -> set[str]:
        found: set[str] = set()
        for match in JAVA_IMPORT.finditer(content):
            parts = tuple(match.group(1).split("."))
            if match.group(2):
                found |= self.by_suffix.get(("java package", parts), set())
            found |= self.by_suffix.get(("java", parts), set())
            # A static or nested import ends with a member of the class.
            if len(parts) > 2:
                found |= self.by_suffix.get(("java", parts[:-1]), set())
        return found

    def _go(self, directory: PurePosixPath, content: str) -> set[str]:
        found: set[str] = set()
        for match in GO_IMPORT.finditer(content):
            for target in re.findall(r'"([^"\n]+)"', match.group(1) or match.group(2)):
                found |= self.go_packages.get(target, set())
        return found

    def _go_import_path(self, package: PurePosixPath) -> str:
        for module_root in (package, *package.parents):
            try:
                go_mod = (self.repo_root / module_root / "go.mod").read_text(encoding="utf-8")
            except OSError:
                continue
            if match := GO_MODULE.search(go_mod):
                relative = package.relative_to(module_root).as_posix()
                name = match.group(1).strip('"')
                return name if relative == "." else f"{name}/{relative}"
        return package.as_posix()


def _python_root(changed: str, module: tuple[str, ...]) -> tuple[str, ...]:
    path = PurePosixPath(changed)
    parts = path.parent.parts if path.stem == "__init__" else path.with_suffix("").parts
    return parts[: len(parts) - len(module)]


def _javascript_module(path: str) -> str:
    """Drop the extension and a trailing /index, the way bundlers and Node resolve them."""
    if _language(path) == "javascript":
        path = path.rsplit(".", 1)[0]
    return path.removesuffix("/index") if path != "index" else "."
