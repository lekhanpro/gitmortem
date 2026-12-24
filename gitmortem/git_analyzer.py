from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import git

EMPTY_TREE_HASH = "4b825dc642cb6eb9a060e54bf8d69288fbee4904"


# Pin the diff format so user settings such as diff.noprefix, color.ui=always,
# or an external diff driver cannot change what the parser sees.
DIFF_FORMAT_ARGS = (
    "--no-color",
    "--no-ext-diff",
    "--no-textconv",
    "--submodule=short",
    "--src-prefix=a/",
    "--dst-prefix=b/",
)


class GitAnalyzerError(RuntimeError):
    """Raised when git analysis fails."""


@dataclass(frozen=True)
class CommitFact:
    hash: str
    short_hash: str
    author: str
    timestamp: str
    message: str
    files_changed: list[str]
    insertions: int
    deletions: int
    parent_hashes: list[str]
    repo_root: str

    @property
    def subject(self) -> str:
        return self.message.splitlines()[0] if self.message else "(no commit message)"


def _open_repo(repo_path: str) -> git.Repo:
    try:
        return git.Repo(repo_path, search_parent_directories=True)
    except git.InvalidGitRepositoryError as exc:
        raise GitAnalyzerError(f"'{repo_path}' is not a git repository.") from exc
    except git.NoSuchPathError as exc:
        raise GitAnalyzerError(f"Repository path '{repo_path}' does not exist.") from exc


def extract_commit(repo_path: str, commit_hash: str) -> CommitFact:
    repo = _open_repo(repo_path)
    commit = _resolve_commit(repo, commit_hash)
    files_changed, insertions, deletions = _diff_stats(repo, commit)
    repo_root = str(Path(repo.working_tree_dir or repo.common_dir).resolve())

    return CommitFact(
        hash=commit.hexsha,
        short_hash=commit.hexsha[:8],
        author=_as_text(str(commit.author)),
        timestamp=commit.committed_datetime.isoformat(),
        message=_as_text(commit.message).strip(),
        files_changed=files_changed,
        insertions=insertions,
        deletions=deletions,
        parent_hashes=[parent.hexsha[:8] for parent in commit.parents],
        repo_root=repo_root,
    )


def get_surrounding_commits(repo_path: str, commit_hash: str, window: int = 10) -> list[CommitFact]:
    repo = _open_repo(repo_path)
    target = extract_commit(repo_path, commit_hash)

    try:
        # Stash entries are commits too, but they were never part of the shipped history.
        ordered_hashes = repo.git.rev_list(
            target.hash, "--exclude=refs/stash", "--all", "--date-order"
        ).splitlines()
    except git.GitCommandError as exc:
        raise GitAnalyzerError("Unable to enumerate git history.") from exc

    try:
        idx = ordered_hashes.index(target.hash)
    except ValueError:
        return [target]

    start = max(0, idx - window)
    end = min(len(ordered_hashes), idx + window + 1)
    selected = list(reversed(ordered_hashes[start:end]))
    shallow = _shallow_boundary(repo)
    return [
        extract_commit(repo_path, commit_id) for commit_id in selected if commit_id not in shallow
    ]


def get_raw_diff(repo_path: str, commit_hash: str) -> str:
    repo = _open_repo(repo_path)
    commit = _resolve_commit(repo, commit_hash)
    return _diff(repo, commit, "--find-renames", "--find-copies")


def _resolve_commit(repo: git.Repo, commit_hash: str) -> git.Commit:
    try:
        return repo.commit(commit_hash)
    except (git.BadName, git.GitError, ValueError) as exc:
        raise GitAnalyzerError(f"Commit '{commit_hash}' could not be resolved.") from exc


def _diff(repo: git.Repo, commit: git.Commit, *options: str) -> str:
    """Diff a commit against its first parent, or the empty tree for a root commit."""
    if commit.parents and commit.hexsha in _shallow_boundary(repo):
        raise GitAnalyzerError(
            f"Commit '{commit.hexsha[:8]}' is at the edge of a shallow clone, so there is no "
            "parent to compare it with. Fetch more history first, for example with "
            "'git fetch --deepen=50' ('fetch-depth: 0' in GitHub Actions)."
        )

    base = commit.parents[0].hexsha if commit.parents else EMPTY_TREE_HASH
    try:
        output = repo.git(c="core.quotePath=false").diff(
            *DIFF_FORMAT_ARGS, *options, base, commit.hexsha, "--"
        )
    except git.GitError as exc:
        raise GitAnalyzerError(f"Failed to build diff for '{commit.hexsha[:8]}'.") from exc
    return _as_text(output)


def _diff_stats(repo: git.Repo, commit: git.Commit) -> tuple[list[str], int, int]:
    files: list[str] = []
    insertions = deletions = 0
    # -z keeps unusual file names literal. Without rename detection both the old and the new
    # path are listed, so dependents of a path that disappeared are still found.
    for entry in _diff(repo, commit, "--numstat", "-z", "--no-renames").split("\0"):
        if not entry.strip():
            continue
        added, removed, name = entry.split("\t", 2)
        files.append(name)
        # Binary files report "-" instead of a count.
        insertions += int(added) if added.isdigit() else 0
        deletions += int(removed) if removed.isdigit() else 0
    return sorted(files), insertions, deletions


def _shallow_boundary(repo: git.Repo) -> set[str]:
    shallow_file = Path(repo.common_dir) / "shallow"
    return set(shallow_file.read_text().split()) if shallow_file.is_file() else set()


def _as_text(value: str | bytes) -> str:
    """Return text that can always be encoded as UTF-8, whatever encoding the repo used."""
    if isinstance(value, bytes):
        return value.decode("utf-8", "replace")
    return value.encode("utf-8", "replace").decode("utf-8")
