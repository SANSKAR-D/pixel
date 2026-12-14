"""Sandboxed read-only filesystem tools (`fs_read`, `fs_search`)."""

from __future__ import annotations

import re
import shutil
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any

from pixel.config import load_config

DEFAULT_MAX_READ_BYTES = 32_768
DEFAULT_MAX_SEARCH_RESULTS = 50
MAX_LINE_PREVIEW_CHARS = 300
IGNORED_DIRS = frozenset({".git", ".venv", "__pycache__", "node_modules", ".pytest_cache"})
_HUNK_RE = re.compile(r"^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@")


def _resolve_roots(allowed_roots: Sequence[str | Path] | None) -> list[Path]:
    roots = allowed_roots if allowed_roots is not None else load_config().paths.allowed_roots
    return [Path(r).expanduser().resolve() for r in roots]


def resolve_allowed_path(
    path: str | Path,
    allowed_roots: Sequence[str | Path] | None = None,
) -> Path:
    """Resolve `path` (including `..` and symlinks) and ensure it is inside `allowed_roots`."""
    resolved_roots = _resolve_roots(allowed_roots)
    if not resolved_roots:
        raise PermissionError("No allowed_roots configured")

    candidate = Path(path).expanduser().resolve()
    if not any(candidate.is_relative_to(root) for root in resolved_roots):
        raise PermissionError(f"Path outside allowed roots: {path}")
    return candidate


def _read_impl(
    path: str,
    start_line: int = 1,
    end_line: int | None = None,
    allowed_roots: Sequence[str | Path] | None = None,
) -> dict[str, Any]:
    if start_line < 1 or (end_line is not None and end_line < start_line):
        return {"ok": False, "error": "Invalid line range"}

    try:
        target = resolve_allowed_path(path, allowed_roots=allowed_roots)
    except (PermissionError, OSError, ValueError) as exc:
        return {"ok": False, "error": str(exc)}

    if not target.is_file():
        return {"ok": False, "error": f"File not found: {path}"}

    try:
        lines = target.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError as exc:
        return {"ok": False, "error": f"Failed to read file: {exc}"}

    selected = lines[start_line - 1 : end_line]
    text = "\n".join(selected)
    encoded = text.encode("utf-8")
    truncated = len(encoded) > DEFAULT_MAX_READ_BYTES
    if truncated:
        text = encoded[:DEFAULT_MAX_READ_BYTES].decode("utf-8", errors="ignore")

    actual_end = start_line + len(selected) - 1 if selected else start_line - 1
    return {
        "ok": True,
        "path": str(target),
        "start_line": start_line,
        "end_line": actual_end,
        "total_lines": len(lines),
        "truncated": truncated,
        "content": text,
    }


def _search_impl(
    query: str,
    path: str = ".",
    max_results: int = DEFAULT_MAX_SEARCH_RESULTS,
    allowed_roots: Sequence[str | Path] | None = None,
) -> dict[str, Any]:
    if not query.strip():
        return {"ok": False, "error": "Query must not be empty"}

    limit = max(1, min(max_results, DEFAULT_MAX_SEARCH_RESULTS))
    resolved_roots = _resolve_roots(allowed_roots)
    try:
        target = resolve_allowed_path(path, allowed_roots=resolved_roots)
    except (PermissionError, OSError, ValueError) as exc:
        return {"ok": False, "error": str(exc)}

    if not target.exists():
        return {"ok": False, "error": f"Path not found: {path}"}

    needle = query.lower()
    matches: list[dict[str, Any]] = []
    truncated = False

    candidates = [target] if target.is_file() else _iter_files(target, resolved_roots)
    for file_path in candidates:
        try:
            content = file_path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        for lineno, line in enumerate(content.splitlines(), start=1):
            if needle in line.lower():
                matches.append(
                    {
                        "path": str(file_path),
                        "line": lineno,
                        "text": line[:MAX_LINE_PREVIEW_CHARS],
                    }
                )
                if len(matches) >= limit:
                    truncated = True
                    return {
                        "ok": True,
                        "query": query,
                        "path": str(target),
                        "matches": matches,
                        "truncated": truncated,
                    }

    return {
        "ok": True,
        "query": query,
        "path": str(target),
        "matches": matches,
        "truncated": truncated,
    }


def _iter_files(root_dir: Path, resolved_roots: list[Path]) -> list[Path]:
    files: list[Path] = []
    for entry in sorted(root_dir.iterdir()):
        if entry.name in IGNORED_DIRS:
            continue
        try:
            resolved = entry.resolve()
        except OSError:
            continue
        if not any(resolved.is_relative_to(r) for r in resolved_roots):
            continue
        if resolved.is_dir():
            files.extend(_iter_files(resolved, resolved_roots))
        elif resolved.is_file():
            files.append(resolved)
    return files


def _parse_hunks(diff: str) -> list[tuple[int, list[str]]]:
    lines = diff.splitlines()
    hunks: list[tuple[int, list[str]]] = []
    idx = 0
    while idx < len(lines):
        line = lines[idx]
        if line.startswith(("--- ", "+++ ")):
            idx += 1
            continue
        match = _HUNK_RE.match(line)
        if not match:
            idx += 1
            continue
        old_start = int(match.group(1))
        idx += 1
        body: list[str] = []
        while idx < len(lines) and not _HUNK_RE.match(lines[idx]):
            body.append(lines[idx])
            idx += 1
        hunks.append((old_start, body))
    return hunks


def _apply_unified_diff(original: str, diff: str) -> str:
    hunks = _parse_hunks(diff)
    if not hunks:
        raise ValueError("Invalid unified diff: no hunks found")

    orig_lines = original.splitlines()
    had_trailing_newline = original.endswith("\n")
    result: list[str] = []
    cursor = 0

    for old_start, body in hunks:
        start_idx = max(old_start - 1, 0)
        if start_idx < cursor or start_idx > len(orig_lines):
            raise ValueError(f"Hunk out of range at line {old_start}")
        result.extend(orig_lines[cursor:start_idx])
        pos = start_idx

        for raw in body:
            if raw.startswith("\\"):
                continue
            if not raw:
                prefix, text = " ", ""
            else:
                prefix, text = raw[0], raw[1:]

            if prefix == " ":
                if pos >= len(orig_lines) or orig_lines[pos] != text:
                    raise ValueError(f"Context mismatch at line {pos + 1}")
                result.append(orig_lines[pos])
                pos += 1
            elif prefix == "-":
                if pos >= len(orig_lines) or orig_lines[pos] != text:
                    raise ValueError(f"Deletion mismatch at line {pos + 1}")
                pos += 1
            elif prefix == "+":
                result.append(text)
            else:
                raise ValueError(f"Unexpected diff line prefix: {prefix!r}")
        cursor = pos

    result.extend(orig_lines[cursor:])
    patched = "\n".join(result)
    if had_trailing_newline or (result and original == ""):
        patched += "\n"
    return patched


def _patch_impl(
    path: str,
    diff: str,
    allowed_roots: Sequence[str | Path] | None = None,
) -> dict[str, Any]:
    if not diff.strip():
        return {"ok": False, "error": "Diff must not be empty"}

    try:
        target = resolve_allowed_path(path, allowed_roots=allowed_roots)
    except (PermissionError, OSError, ValueError) as exc:
        return {"ok": False, "error": str(exc)}

    if not target.is_file():
        return {"ok": False, "error": f"File not found: {path}"}

    try:
        original = target.read_text(encoding="utf-8")
        patched = _apply_unified_diff(original, diff)
    except (OSError, ValueError) as exc:
        return {"ok": False, "error": str(exc)}

    backup_path = target.with_name(f"{target.name}.bak")
    try:
        shutil.copy2(target, backup_path)
        target.write_text(patched, encoding="utf-8")
    except OSError as exc:
        return {"ok": False, "error": f"Failed to write patch: {exc}"}

    return {
        "ok": True,
        "path": str(target),
        "backup_path": str(backup_path),
        "hunks_applied": len(_parse_hunks(diff)),
    }


def fs_read(path: str, start_line: int = 1, end_line: int | None = None) -> dict[str, Any]:
    """Read a UTF-8 text file inside allowed roots, optionally slicing by 1-based line numbers."""
    return _read_impl(path=path, start_line=start_line, end_line=end_line)


def fs_search(
    query: str,
    path: str = ".",
    max_results: int = DEFAULT_MAX_SEARCH_RESULTS,
) -> dict[str, Any]:
    """Search files inside allowed roots for a case-insensitive substring match."""
    return _search_impl(query=query, path=path, max_results=max_results)


def fs_patch(path: str, diff: str) -> dict[str, Any]:
    """Apply a unified diff to a file inside allowed roots after creating a `.bak` backup."""
    return _patch_impl(path=path, diff=diff)


def create_fs_tools(
    allowed_roots: Sequence[str | Path] | None = None,
) -> tuple[
    Callable[..., dict[str, Any]],
    Callable[..., dict[str, Any]],
    Callable[..., dict[str, Any]],
]:
    """Return `(fs_read, fs_search, fs_patch)` tools bound to explicit `allowed_roots`."""
    roots = list(allowed_roots) if allowed_roots is not None else None

    def bound_read(path: str, start_line: int = 1, end_line: int | None = None) -> dict[str, Any]:
        """Read a UTF-8 text file inside allowed roots, optionally slicing by 1-based lines."""
        return _read_impl(path=path, start_line=start_line, end_line=end_line, allowed_roots=roots)

    def bound_search(
        query: str,
        path: str = ".",
        max_results: int = DEFAULT_MAX_SEARCH_RESULTS,
    ) -> dict[str, Any]:
        """Search files inside allowed roots for a case-insensitive substring match."""
        return _search_impl(query=query, path=path, max_results=max_results, allowed_roots=roots)

    def bound_patch(path: str, diff: str) -> dict[str, Any]:
        """Apply a unified diff to a file inside allowed roots after creating a `.bak` backup."""
        return _patch_impl(path=path, diff=diff, allowed_roots=roots)

    bound_read.__name__ = "fs_read"
    bound_search.__name__ = "fs_search"
    bound_patch.__name__ = "fs_patch"
    return bound_read, bound_search, bound_patch
