"""T2 high-risk tools (`shell_exec`, `fs_delete`, `git_push`) gated by approval (P2-10)."""

from __future__ import annotations

import shutil
import subprocess
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any

from pixel.tools.fs import _resolve_roots, resolve_allowed_path

DEFAULT_MAX_OUTPUT_BYTES = 16_384


def _shell_exec_impl(
    command: str,
    cwd: str = ".",
    timeout_seconds: float = 30.0,
    allowed_roots: Sequence[str | Path] | None = None,
) -> dict[str, Any]:
    if not command.strip():
        return {"ok": False, "error": "Command must not be empty"}
    try:
        target_cwd = resolve_allowed_path(cwd, allowed_roots=allowed_roots)
    except (PermissionError, OSError, ValueError) as exc:
        return {"ok": False, "error": str(exc)}
    if not target_cwd.is_dir():
        return {"ok": False, "error": f"Directory not found: {cwd}"}

    try:
        proc = subprocess.run(
            command,
            cwd=target_cwd,
            shell=True,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout_seconds,
        )
    except subprocess.TimeoutExpired:
        return {"ok": False, "error": f"Command timed out after {timeout_seconds}s"}

    raw_out = (proc.stdout + ("\n" + proc.stderr if proc.stderr else "")).strip()
    encoded = raw_out.encode("utf-8")
    truncated = len(encoded) > DEFAULT_MAX_OUTPUT_BYTES
    output = (
        encoded[:DEFAULT_MAX_OUTPUT_BYTES].decode("utf-8", errors="replace")
        if truncated
        else raw_out
    )
    return {
        "ok": proc.returncode == 0,
        "returncode": proc.returncode,
        "output": output,
        "truncated": truncated,
    }


def _fs_delete_impl(
    path: str,
    allowed_roots: Sequence[str | Path] | None = None,
) -> dict[str, Any]:
    try:
        target = resolve_allowed_path(path, allowed_roots=allowed_roots)
    except (PermissionError, OSError, ValueError) as exc:
        return {"ok": False, "error": str(exc)}

    roots = _resolve_roots(allowed_roots)
    if target in roots:
        return {"ok": False, "error": "Refusing to delete configured allowed_root directory"}
    if not target.exists():
        return {"ok": False, "error": f"Path not found: {path}"}

    if target.is_dir():
        shutil.rmtree(target)
    else:
        target.unlink()
    return {"ok": True, "deleted": str(target)}


def _git_push_impl(
    repo: str = ".",
    remote: str = "origin",
    branch: str = "",
    allowed_roots: Sequence[str | Path] | None = None,
) -> dict[str, Any]:
    try:
        target_repo = resolve_allowed_path(repo, allowed_roots=allowed_roots)
    except (PermissionError, OSError, ValueError) as exc:
        return {"ok": False, "error": str(exc)}
    if not target_repo.is_dir():
        return {"ok": False, "error": f"Repository not found: {repo}"}

    args = ["git", "push", remote.strip() or "origin"]
    if branch.strip():
        args.append(branch.strip())
    proc = subprocess.run(
        args,
        cwd=target_repo,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    output = (proc.stdout + ("\n" + proc.stderr if proc.stderr else "")).strip()
    return {
        "ok": proc.returncode == 0,
        "returncode": proc.returncode,
        "output": output[:DEFAULT_MAX_OUTPUT_BYTES],
    }


def shell_exec(command: str, cwd: str = ".", timeout_seconds: float = 30.0) -> dict[str, Any]:
    """Execute a shell command inside `cwd` within allowed roots (T2, requires approval)."""
    return _shell_exec_impl(command=command, cwd=cwd, timeout_seconds=timeout_seconds)


def fs_delete(path: str) -> dict[str, Any]:
    """Delete a file or directory inside allowed roots (T2, requires approval)."""
    return _fs_delete_impl(path=path)


def git_push(repo: str = ".", remote: str = "origin", branch: str = "") -> dict[str, Any]:
    """Push commits from `repo` to `remote` (T2, requires approval)."""
    return _git_push_impl(repo=repo, remote=remote, branch=branch)


def create_t2_tools(
    allowed_roots: Sequence[str | Path] | None = None,
) -> tuple[Callable[..., Any], Callable[..., Any], Callable[..., Any]]:
    """Return `(shell_exec, fs_delete, git_push)` bound to `allowed_roots`."""
    roots = list(allowed_roots) if allowed_roots is not None else None

    def bound_shell(command: str, cwd: str = ".", timeout_seconds: float = 30.0) -> dict[str, Any]:
        """Execute a shell command inside `cwd` within allowed roots (T2, requires approval)."""
        return _shell_exec_impl(
            command=command,
            cwd=cwd,
            timeout_seconds=timeout_seconds,
            allowed_roots=roots,
        )

    def bound_delete(path: str) -> dict[str, Any]:
        """Delete a file or directory inside allowed roots (T2, requires approval)."""
        return _fs_delete_impl(path=path, allowed_roots=roots)

    def bound_push(repo: str = ".", remote: str = "origin", branch: str = "") -> dict[str, Any]:
        """Push commits from `repo` to `remote` (T2, requires approval)."""
        return _git_push_impl(repo=repo, remote=remote, branch=branch, allowed_roots=roots)

    bound_shell.__name__ = "shell_exec"
    bound_delete.__name__ = "fs_delete"
    bound_push.__name__ = "git_push"
    return bound_shell, bound_delete, bound_push
