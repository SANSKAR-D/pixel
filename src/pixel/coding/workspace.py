"""Git worktree isolation (create, diff, apply, revert) inside allowed roots."""

from __future__ import annotations

import re
import subprocess
from collections.abc import Sequence
from pathlib import Path

from pydantic import BaseModel

from pixel.tools.fs import resolve_allowed_path

from .events import Diff

DEFAULT_MAX_DIFF_BYTES = 65_536
_SAFE_ID_RE = re.compile(r"[^A-Za-z0-9._-]+")


class WorktreeInfo(BaseModel):
    """Metadata for an isolated git worktree and branch."""

    task_id: str
    repo: Path
    worktree: Path
    branch: str
    base_branch: str


def _run_git(cwd: Path, *args: str, check: bool = True) -> subprocess.CompletedProcess[str]:
    proc = subprocess.run(
        ["git", *args],
        cwd=cwd,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    if check and proc.returncode != 0:
        msg = proc.stderr.strip() or proc.stdout.strip() or f"git {' '.join(args)} failed"
        raise RuntimeError(msg)
    return proc


def _sanitize_task_id(task_id: str) -> str:
    cleaned = _SAFE_ID_RE.sub("-", task_id.strip()).strip("-.")
    if not cleaned:
        raise ValueError(f"Invalid task_id: {task_id!r}")
    return cleaned


def _ensure_git_exclude(repo: Path, pattern: str) -> None:
    exclude_rel = _run_git(repo, "rev-parse", "--git-path", "info/exclude").stdout.strip()
    exclude_path = Path(exclude_rel)
    if not exclude_path.is_absolute():
        exclude_path = repo / exclude_path
    exclude_path.parent.mkdir(parents=True, exist_ok=True)
    existing = exclude_path.read_text(encoding="utf-8") if exclude_path.is_file() else ""
    if pattern not in existing.splitlines():
        prefix = "\n" if existing and not existing.endswith("\n") else ""
        exclude_path.write_text(f"{existing}{prefix}{pattern}\n", encoding="utf-8")


def create_worktree(
    repo: Path | str,
    task_id: str,
    *,
    allowed_roots: Sequence[str | Path] | None = None,
    worktree_root: Path | str | None = None,
) -> WorktreeInfo:
    """Create a `pixel/<task_id>` branch and git worktree inside `allowed_roots`."""
    resolved_repo = resolve_allowed_path(repo, allowed_roots=allowed_roots)
    if not resolved_repo.is_dir():
        raise FileNotFoundError(f"Repository directory not found: {repo}")

    top_level = Path(
        _run_git(resolved_repo, "rev-parse", "--show-toplevel").stdout.strip()
    ).resolve()
    resolved_repo = resolve_allowed_path(top_level, allowed_roots=allowed_roots)

    base_branch = _run_git(resolved_repo, "rev-parse", "--abbrev-ref", "HEAD").stdout.strip()
    if base_branch == "HEAD":
        base_branch = _run_git(resolved_repo, "rev-parse", "HEAD").stdout.strip()

    safe_id = _sanitize_task_id(task_id)
    branch = f"pixel/{safe_id}"
    base_dir = (
        Path(worktree_root) if worktree_root is not None else resolved_repo / ".pixel-worktrees"
    )
    target_worktree = resolve_allowed_path(base_dir / safe_id, allowed_roots=allowed_roots)
    target_worktree.parent.mkdir(parents=True, exist_ok=True)

    if target_worktree.is_relative_to(resolved_repo):
        _ensure_git_exclude(resolved_repo, ".pixel-worktrees/")

    _run_git(resolved_repo, "worktree", "add", "-b", branch, str(target_worktree), "HEAD")
    return WorktreeInfo(
        task_id=task_id,
        repo=resolved_repo,
        worktree=target_worktree,
        branch=branch,
        base_branch=base_branch,
    )


def diff_worktree(info: WorktreeInfo, *, max_bytes: int = DEFAULT_MAX_DIFF_BYTES) -> Diff:
    """Collect a unified diff (including untracked files) from `info.worktree`."""
    untracked = _run_git(
        info.worktree, "ls-files", "--others", "--exclude-standard"
    ).stdout.splitlines()
    if untracked:
        _run_git(info.worktree, "add", "-N", "--", *untracked)

    patch_raw = _run_git(info.worktree, "diff", "HEAD").stdout
    numstat = _run_git(info.worktree, "diff", "--numstat", "HEAD").stdout.splitlines()

    files_changed: list[str] = []
    insertions = 0
    deletions = 0
    for line in numstat:
        parts = line.split("\t", 2)
        if len(parts) != 3:
            continue
        add_s, rem_s, fpath = parts
        files_changed.append(fpath)
        if add_s.isdigit():
            insertions += int(add_s)
        if rem_s.isdigit():
            deletions += int(rem_s)

    encoded = patch_raw.encode("utf-8")
    truncated = len(encoded) > max_bytes
    patch = encoded[:max_bytes].decode("utf-8", errors="replace") if truncated else patch_raw
    return Diff(
        task_id=info.task_id,
        patch=patch,
        files_changed=files_changed,
        insertions=insertions,
        deletions=deletions,
        truncated=truncated,
    )


def apply_worktree(info: WorktreeInfo) -> None:
    """Commit worktree changes, merge `info.branch` into `info.repo`, and remove the worktree."""
    _run_git(info.worktree, "add", "-A")
    has_staged = _run_git(info.worktree, "diff", "--cached", "--quiet", check=False).returncode != 0
    if has_staged:
        _run_git(info.worktree, "commit", "-m", f"pixel: apply {info.task_id}")

    merge_proc = _run_git(
        info.repo,
        "merge",
        "--no-ff",
        "-m",
        f"Merge {info.branch}",
        info.branch,
        check=False,
    )
    if merge_proc.returncode != 0:
        _run_git(info.repo, "merge", "--abort", check=False)
        msg = merge_proc.stderr.strip() or merge_proc.stdout.strip() or "git merge failed"
        raise RuntimeError(f"Failed to apply worktree {info.branch}: {msg}")

    _run_git(info.repo, "worktree", "remove", "--force", str(info.worktree))
    _run_git(info.repo, "branch", "-d", info.branch)
    _run_git(info.repo, "worktree", "prune")


def revert_worktree(info: WorktreeInfo) -> None:
    """Discard worktree changes, remove the worktree, and delete `info.branch`."""
    if info.worktree.exists():
        _run_git(info.repo, "worktree", "remove", "--force", str(info.worktree))
    _run_git(info.repo, "worktree", "prune")
    _run_git(info.repo, "branch", "-D", info.branch, check=False)
