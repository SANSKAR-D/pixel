"""ADK memory tools (`mem_add`, `mem_edit`, `mem_delete`, `mem_search`) with soft-delete trash."""

from __future__ import annotations

import re
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from pixel.memory.embeddings import Embedder
from pixel.memory.format import (
    MemoryDocument,
    MemoryEntry,
    MemoryFrontmatter,
    parse_memory_markdown,
    render_memory_markdown,
)
from pixel.memory.indexer import MemoryIndex

_SAFE_TOPIC_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]*$")


def _resolve_topic_file(memory_dir: Path, topic: str) -> tuple[str, Path]:
    clean = topic.strip()
    if not _SAFE_TOPIC_RE.match(clean):
        raise ValueError(f"Invalid memory topic: {topic!r}")
    root = memory_dir.expanduser().resolve()
    target = (root / f"{clean}.md").resolve()
    if not target.is_relative_to(root):
        raise PermissionError(f"Topic escapes memory directory: {topic!r}")
    return clean, target


def _write_trash(memory_dir: Path, topic: str, removed_lines: list[str]) -> Path:
    trash_dir = memory_dir.expanduser().resolve() / ".trash"
    trash_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    trash_file = trash_dir / f"{topic}.{stamp}.md"
    content = "\n".join(f"- {line}" for line in removed_lines) + "\n"
    trash_file.write_text(content, encoding="utf-8")
    return trash_file


def create_memory_tools(
    memory_dir: str | Path,
    *,
    index: MemoryIndex | None = None,
    embedder: Embedder | None = None,
) -> tuple[Callable[..., Any], ...]:
    """Return `(mem_add, mem_edit, mem_delete, mem_search)` bound to `memory_dir`."""
    root = Path(memory_dir).expanduser().resolve()
    active_index: MemoryIndex | None = index

    def _get_index() -> MemoryIndex:
        nonlocal active_index
        if active_index is None:
            active_index = MemoryIndex(root / ".index.sqlite", embedder=embedder)
        return active_index

    def _sync_index() -> None:
        if root.is_dir():
            _get_index().rebuild(root)

    def mem_add(topic: str, fact: str, tags: list[str] | None = None) -> dict[str, Any]:
        """Add a new bulleted memory fact to `topic` in `~/.pixel/memory/<topic>.md`."""
        clean_fact = fact.strip()
        if not clean_fact:
            return {"ok": False, "error": "Fact must not be empty"}
        try:
            clean_topic, path = _resolve_topic_file(root, topic)
        except (ValueError, PermissionError) as exc:
            return {"ok": False, "error": str(exc)}

        root.mkdir(parents=True, exist_ok=True)
        now = datetime.now(UTC)
        if path.is_file():
            doc = parse_memory_markdown(
                path.read_text(encoding="utf-8", errors="replace"),
                default_topic=clean_topic,
                path=path,
            )
            doc.frontmatter.updated = now
            if tags:
                existing_tags = set(doc.frontmatter.tags)
                for t in tags:
                    if t.strip() and t.strip() not in existing_tags:
                        doc.frontmatter.tags.append(t.strip())
                        existing_tags.add(t.strip())
        else:
            doc = MemoryDocument(
                frontmatter=MemoryFrontmatter(
                    topic=clean_topic,
                    updated=now,
                    tags=[t.strip() for t in (tags or []) if t.strip()],
                ),
                title=clean_topic.replace("-", " ").title(),
                entries=[],
                path=path,
            )

        doc.entries.append(MemoryEntry(topic=clean_topic, text=clean_fact))
        path.write_text(render_memory_markdown(doc), encoding="utf-8")
        _sync_index()
        return {"ok": True, "topic": clean_topic, "fact": clean_fact, "path": str(path)}

    def mem_edit(topic: str, old_text: str, new_text: str) -> dict[str, Any]:
        """Edit an existing memory bullet in `topic` matching `old_text` to `new_text`."""
        clean_old = old_text.strip()
        clean_new = new_text.strip()
        if not clean_old or not clean_new:
            return {"ok": False, "error": "Both old_text and new_text must be non-empty"}
        try:
            clean_topic, path = _resolve_topic_file(root, topic)
        except (ValueError, PermissionError) as exc:
            return {"ok": False, "error": str(exc)}
        if not path.is_file():
            return {"ok": False, "error": f"Memory topic not found: {clean_topic}"}

        doc = parse_memory_markdown(
            path.read_text(encoding="utf-8", errors="replace"),
            default_topic=clean_topic,
            path=path,
        )
        updated_count = 0
        for entry in doc.entries:
            if entry.text == clean_old or clean_old.lower() in entry.text.lower():
                entry.text = clean_new
                updated_count += 1
                break
        if updated_count == 0:
            return {"ok": False, "error": f"No entry matching {clean_old!r} in {clean_topic}"}

        doc.frontmatter.updated = datetime.now(UTC)
        path.write_text(render_memory_markdown(doc), encoding="utf-8")
        _sync_index()
        return {"ok": True, "topic": clean_topic, "updated": updated_count}

    def mem_delete(topic: str, text_or_query: str) -> dict[str, Any]:
        """Soft-delete matching memory fact(s) from `topic`, moving them into `.trash/`."""
        needle = text_or_query.strip()
        if not needle:
            return {"ok": False, "error": "text_or_query must not be empty"}
        try:
            clean_topic, path = _resolve_topic_file(root, topic)
        except (ValueError, PermissionError) as exc:
            return {"ok": False, "error": str(exc)}
        if not path.is_file():
            return {"ok": False, "error": f"Memory topic not found: {clean_topic}"}

        doc = parse_memory_markdown(
            path.read_text(encoding="utf-8", errors="replace"),
            default_topic=clean_topic,
            path=path,
        )
        kept: list[MemoryEntry] = []
        removed: list[str] = []
        for entry in doc.entries:
            if entry.text == needle or needle.lower() in entry.text.lower():
                removed.append(entry.text)
            else:
                kept.append(entry)

        if not removed:
            return {"ok": False, "error": f"No entry matching {needle!r} in {clean_topic}"}

        trash_path = _write_trash(root, clean_topic, removed)
        doc.entries = kept
        doc.frontmatter.updated = datetime.now(UTC)
        path.write_text(render_memory_markdown(doc), encoding="utf-8")
        _sync_index()
        return {
            "ok": True,
            "topic": clean_topic,
            "deleted_count": len(removed),
            "trash_path": str(trash_path),
        }

    def mem_search(query: str, limit: int = 5, topic: str = "") -> dict[str, Any]:
        """Search long-term memory using hybrid FTS5 + vector ranking."""
        if not query.strip():
            return {"ok": False, "error": "Query must not be empty"}
        _sync_index()
        hits = _get_index().search_hybrid(
            query,
            limit=max(1, min(limit, 20)),
            topic=topic.strip() or None,
        )
        return {
            "ok": True,
            "count": len(hits),
            "hits": [
                {
                    "topic": h.topic,
                    "text": h.text,
                    "line_number": h.line_number,
                    "score": round(h.score, 6),
                }
                for h in hits
            ],
        }

    return mem_add, mem_edit, mem_delete, mem_search
