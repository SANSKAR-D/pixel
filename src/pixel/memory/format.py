"""Parser and renderer for Pixel's `~/.pixel/memory/*.md` format (P2-01)."""

from __future__ import annotations

import re
from datetime import datetime
from pathlib import Path
from typing import Any

import yaml
from pydantic import BaseModel, Field

_BULLET_RE = re.compile(r"^\s*[-*]\s+(.+?)\s*$")
_TITLE_RE = re.compile(r"^#\s+(.+?)\s*$")


class MemoryFrontmatter(BaseModel):
    """YAML frontmatter metadata for a memory topic file."""

    topic: str
    updated: datetime | None = None
    tags: list[str] = Field(default_factory=list)
    summary: str | None = None


class MemoryEntry(BaseModel):
    """Single bulleted memory fact."""

    topic: str
    text: str
    line_number: int = 1


class MemoryDocument(BaseModel):
    """Parsed representation of a `~/.pixel/memory/<topic>.md` file."""

    frontmatter: MemoryFrontmatter
    entries: list[MemoryEntry] = Field(default_factory=list)
    title: str | None = None
    path: Path | None = None


def _split_frontmatter(text: str) -> tuple[dict[str, Any], list[str], int]:
    """Return `(frontmatter_dict, body_lines, body_start_line_1based)`."""
    lines = text.splitlines()
    if not lines or lines[0].strip() != "---":
        return {}, lines, 1

    for idx in range(1, len(lines)):
        if lines[idx].strip() == "---":
            raw_yaml = "\n".join(lines[1:idx])
            try:
                parsed = yaml.safe_load(raw_yaml) if raw_yaml.strip() else {}
            except yaml.YAMLError as exc:
                raise ValueError(f"Invalid YAML frontmatter: {exc}") from exc
            if parsed is None:
                parsed = {}
            if not isinstance(parsed, dict):
                raise ValueError("Memory frontmatter must be a YAML mapping")
            return parsed, lines[idx + 1 :], idx + 2

    raise ValueError("Unterminated YAML frontmatter")


def parse_memory_markdown(
    text: str,
    *,
    default_topic: str = "general",
    path: Path | None = None,
) -> MemoryDocument:
    """Parse a memory Markdown document into `MemoryDocument`."""
    meta, body_lines, start_line = _split_frontmatter(text)
    topic = str(meta.get("topic") or (path.stem if path else default_topic)).strip()
    if not topic:
        topic = default_topic

    raw_tags = meta.get("tags") or []
    tags = (
        [str(t).strip() for t in raw_tags if str(t).strip()] if isinstance(raw_tags, list) else []
    )

    frontmatter = MemoryFrontmatter(
        topic=topic,
        updated=meta.get("updated"),
        tags=tags,
        summary=str(meta["summary"]).strip() if meta.get("summary") is not None else None,
    )

    title: str | None = None
    entries: list[MemoryEntry] = []
    for offset, line in enumerate(body_lines):
        line_no = start_line + offset
        if title is None:
            title_match = _TITLE_RE.match(line.strip())
            if title_match:
                title = title_match.group(1)
                continue
        bullet_match = _BULLET_RE.match(line)
        if bullet_match:
            entries.append(
                MemoryEntry(
                    topic=topic,
                    text=bullet_match.group(1),
                    line_number=line_no,
                )
            )

    return MemoryDocument(frontmatter=frontmatter, entries=entries, title=title, path=path)


def render_memory_markdown(doc: MemoryDocument) -> str:
    """Render a `MemoryDocument` back to clean frontmatter + bullet Markdown."""
    fm_data: dict[str, Any] = {"topic": doc.frontmatter.topic}
    if doc.frontmatter.updated is not None:
        fm_data["updated"] = doc.frontmatter.updated.isoformat()
    if doc.frontmatter.tags:
        fm_data["tags"] = doc.frontmatter.tags
    if doc.frontmatter.summary:
        fm_data["summary"] = doc.frontmatter.summary

    yaml_block = yaml.safe_dump(fm_data, sort_keys=False, allow_unicode=True).strip()
    parts = ["---", yaml_block, "---", ""]
    if doc.title:
        parts.extend([f"# {doc.title}", ""])
    for entry in doc.entries:
        parts.append(f"- {entry.text}")
    return "\n".join(parts).rstrip() + "\n"
