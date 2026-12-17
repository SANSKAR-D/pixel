"""Custom ADK BaseMemoryService and per-turn top-k memory injection (P2-06)."""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Sequence
from datetime import UTC, datetime
from pathlib import Path

from google.adk.agents.callback_context import CallbackContext
from google.adk.memory import BaseMemoryService
from google.adk.memory.base_memory_service import SearchMemoryResponse
from google.adk.memory.memory_entry import MemoryEntry as AdkMemoryEntry
from google.adk.models.llm_request import LlmRequest
from google.adk.models.llm_response import LlmResponse
from google.adk.sessions import Session
from google.genai import types

from .embeddings import Embedder
from .format import (
    MemoryDocument,
    MemoryEntry,
    MemoryFrontmatter,
    parse_memory_markdown,
    render_memory_markdown,
)
from .indexer import MemoryIndex, MemorySearchHit

DEFAULT_TOP_K = 5
DEFAULT_MAX_MEMORY_TOKENS = 400


def format_top_k_memories(
    hits: Sequence[MemorySearchHit],
    *,
    max_tokens: int = DEFAULT_MAX_MEMORY_TOKENS,
) -> str:
    """Format memory hits as bullets capped at roughly `max_tokens` (~4 chars/token)."""
    if not hits or max_tokens <= 0:
        return ""
    max_chars = max_tokens * 4
    lines: list[str] = []
    used = 0
    for hit in hits:
        line = f"- [{hit.topic}] {hit.text}"
        cost = len(line) + (1 if lines else 0)
        if used + cost > max_chars:
            break
        lines.append(line)
        used += cost
    return "\n".join(lines)


class PixelMemoryService(BaseMemoryService):
    """ADK `BaseMemoryService` backed by `~/.pixel/memory/*.md` and `MemoryIndex`."""

    def __init__(
        self,
        memory_dir: str | Path,
        *,
        index: MemoryIndex | None = None,
        embedder: Embedder | None = None,
        top_k: int = DEFAULT_TOP_K,
    ) -> None:
        self._memory_dir = Path(memory_dir).expanduser().resolve()
        self._index = (
            index
            if index is not None
            else MemoryIndex(self._memory_dir / ".index.sqlite", embedder=embedder)
        )
        self._top_k = top_k
        if self._memory_dir.is_dir():
            self._index.rebuild(self._memory_dir)

    @property
    def index(self) -> MemoryIndex:
        return self._index

    async def add_session_to_memory(self, session: Session) -> None:
        """Persist user utterances from `session` into `sessions.md` and rebuild index."""
        texts: list[str] = []
        for event in session.events:
            if event.author == "user" and event.content and event.content.parts:
                text = " ".join(p.text.strip() for p in event.content.parts if p.text).strip()
                if text:
                    texts.append(text)
        if not texts:
            return

        self._memory_dir.mkdir(parents=True, exist_ok=True)
        sessions_file = self._memory_dir / "sessions.md"
        if sessions_file.is_file():
            doc = parse_memory_markdown(
                sessions_file.read_text(encoding="utf-8", errors="replace"),
                default_topic="sessions",
                path=sessions_file,
            )
        else:
            doc = MemoryDocument(
                frontmatter=MemoryFrontmatter(topic="sessions"),
                title="Sessions",
                entries=[],
                path=sessions_file,
            )
        existing = {e.text for e in doc.entries}
        added = False
        for t in texts:
            if t not in existing:
                doc.entries.append(MemoryEntry(topic="sessions", text=t))
                existing.add(t)
                added = True
        if added:
            doc.frontmatter.updated = datetime.now(UTC)
            sessions_file.write_text(render_memory_markdown(doc), encoding="utf-8")
            self._index.rebuild(self._memory_dir)

    async def search_memory(
        self,
        *,
        app_name: str,
        user_id: str,
        query: str,
    ) -> SearchMemoryResponse:
        """Search long-term memory using hybrid FTS5 + vector ranking."""
        del app_name, user_id
        hits = self._index.search_hybrid(query, limit=self._top_k)
        memories = [
            AdkMemoryEntry(
                content=types.Content(
                    role="user",
                    parts=[types.Part(text=f"[{h.topic}] {h.text}")],
                ),
                author="memory",
                id=f"{h.topic}:{h.line_number}",
            )
            for h in hits
        ]
        return SearchMemoryResponse(memories=memories)


def _last_user_query(llm_request: LlmRequest) -> str:
    for content in reversed(llm_request.contents):
        if content.role == "user" and content.parts:
            text = " ".join(p.text.strip() for p in content.parts if p.text).strip()
            if text:
                return text
    return ""


def make_memory_before_model_callback(
    index: MemoryIndex,
    *,
    top_k: int = DEFAULT_TOP_K,
    max_tokens: int = DEFAULT_MAX_MEMORY_TOKENS,
) -> Callable[[CallbackContext, LlmRequest], Awaitable[LlmResponse | None]]:
    """Inject top-k relevant long-term memories (under `max_tokens`) per model turn."""

    async def _before_model(
        callback_context: CallbackContext,
        llm_request: LlmRequest,
    ) -> LlmResponse | None:
        del callback_context
        query = _last_user_query(llm_request)
        if not query:
            return None
        hits = index.search_hybrid(query, limit=top_k)
        block = format_top_k_memories(hits, max_tokens=max_tokens)
        if not block:
            return None

        existing = llm_request.config.system_instruction or ""
        addition = f"\n\n[Long-term Memory]\n{block}"
        llm_request.config.system_instruction = f"{existing}{addition}".strip()
        return None

    return _before_model
