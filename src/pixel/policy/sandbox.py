"""Centralized path sandbox enforcing allowed roots, symlink, `..`, UNC, and null-byte checks."""

from __future__ import annotations

from collections.abc import Sequence
from pathlib import Path

from pixel.config import load_config


def resolve_roots(allowed_roots: Sequence[str | Path] | None) -> list[Path]:
    """Resolve configured `allowed_roots` to canonical absolute `Path` objects."""
    roots = allowed_roots if allowed_roots is not None else load_config().paths.allowed_roots
    return [Path(r).expanduser().resolve() for r in roots]


def resolve_allowed_path(
    path: str | Path,
    allowed_roots: Sequence[str | Path] | None = None,
) -> Path:
    """Resolve `path` (symlinks, `..`) and verify it stays inside `allowed_roots`."""
    raw = str(path)
    if not raw.strip():
        raise PermissionError("Path must not be empty")
    if "\x00" in raw:
        raise PermissionError("Path contains null byte")
    if raw.startswith(("\\\\", "//")):
        raise PermissionError(f"UNC or device path not allowed: {path}")

    resolved_roots = resolve_roots(allowed_roots)
    if not resolved_roots:
        raise PermissionError("No allowed_roots configured")

    candidate = Path(raw).expanduser().resolve()
    if not any(candidate.is_relative_to(root) for root in resolved_roots):
        raise PermissionError(f"Path outside allowed roots: {path}")
    return candidate
