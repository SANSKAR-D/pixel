"""Skill loader tools (`skill_list`, `skill_load`) for on-demand skill instructions."""

from __future__ import annotations

from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any

import yaml

from pixel.config import load_config

DEFAULT_MAX_SKILL_BYTES = 32_768


def _resolve_skill_roots(skills_dirs: Sequence[str | Path] | None) -> list[Path]:
    dirs = skills_dirs if skills_dirs is not None else load_config().paths.skills_dirs
    return [Path(d).expanduser().resolve() for d in dirs]


def _parse_frontmatter(text: str) -> tuple[dict[str, Any], str]:
    """Split optional YAML frontmatter from markdown body."""
    lines = text.splitlines()
    if not lines or lines[0].strip() != "---":
        return {}, text

    for idx in range(1, len(lines)):
        if lines[idx].strip() == "---":
            raw_meta = "\n".join(lines[1:idx])
            body = "\n".join(lines[idx + 1 :]).lstrip("\r\n")
            try:
                parsed = yaml.safe_load(raw_meta)
            except yaml.YAMLError:
                return {}, text
            if isinstance(parsed, dict):
                return parsed, body
            return {}, text
    return {}, text


def _discover_skills(
    skills_dirs: Sequence[str | Path] | None = None,
) -> dict[str, tuple[str, Path]]:
    """Return `{skill_name: (description, skill_file_path)}` from configured skill roots."""
    found: dict[str, tuple[str, Path]] = {}
    for root in _resolve_skill_roots(skills_dirs):
        if not root.is_dir():
            continue
        for entry in sorted(root.iterdir()):
            if not entry.is_dir():
                continue
            skill_file = (entry / "SKILL.md").resolve()
            # Guard against symlinks escaping the skill root.
            if not skill_file.is_relative_to(root) or not skill_file.is_file():
                continue
            try:
                text = skill_file.read_text(encoding="utf-8", errors="replace")
            except OSError:
                continue
            meta, _ = _parse_frontmatter(text)
            name = str(meta.get("name") or entry.name).strip()
            if not name or name in found:
                continue
            description = str(meta.get("description") or "").strip()
            found[name] = (description, skill_file)
    return found


def _list_impl(skills_dirs: Sequence[str | Path] | None = None) -> dict[str, Any]:
    discovered = _discover_skills(skills_dirs)
    skills = [{"name": name, "description": desc} for name, (desc, _) in sorted(discovered.items())]
    return {"ok": True, "skills": skills, "count": len(skills)}


def _load_impl(
    name: str,
    skills_dirs: Sequence[str | Path] | None = None,
    max_bytes: int = DEFAULT_MAX_SKILL_BYTES,
) -> dict[str, Any]:
    clean_name = name.strip()
    if not clean_name or "/" in clean_name or "\\" in clean_name or ".." in clean_name:
        return {"ok": False, "error": f"Invalid skill name: {name!r}"}

    discovered = _discover_skills(skills_dirs)
    if clean_name not in discovered:
        return {"ok": False, "error": f"Skill not found: {clean_name}"}

    description, skill_file = discovered[clean_name]
    try:
        raw = skill_file.read_bytes()
    except OSError as exc:
        return {"ok": False, "error": f"Failed to read skill {clean_name}: {exc}"}

    truncated = len(raw) > max_bytes
    text = raw[:max_bytes].decode("utf-8", errors="replace")
    _, body = _parse_frontmatter(text)
    return {
        "ok": True,
        "name": clean_name,
        "description": description,
        "instructions": body,
        "path": str(skill_file),
        "truncated": truncated,
    }


def skill_list() -> dict[str, Any]:
    """List available skills with name and short description only."""
    return _list_impl()


def skill_load(name: str) -> dict[str, Any]:
    """Load the full SKILL.md instructions for a named skill on demand."""
    return _load_impl(name=name)


def create_skill_tools(
    skills_dirs: Sequence[str | Path] | None = None,
) -> tuple[Callable[[], dict[str, Any]], Callable[[str], dict[str, Any]]]:
    """Return `(skill_list, skill_load)` tools bound to explicit `skills_dirs`."""
    dirs = list(skills_dirs) if skills_dirs is not None else None

    def bound_list() -> dict[str, Any]:
        """List available skills with their name and short description."""
        return _list_impl(skills_dirs=dirs)

    def bound_load(name: str) -> dict[str, Any]:
        """Load the full SKILL.md instructions for a named skill on demand."""
        return _load_impl(name=name, skills_dirs=dirs)

    bound_list.__name__ = "skill_list"
    bound_load.__name__ = "skill_load"
    return bound_list, bound_load
