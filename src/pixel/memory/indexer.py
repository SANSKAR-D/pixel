"""Memory directory loader and derived SQLite FTS5 index (P2-02)."""

from __future__ import annotations

import re
import sqlite3
import threading
from pathlib import Path

from pydantic import BaseModel

from .embeddings import (
    Embedder,
    LocalHashEmbedder,
    cosine_similarity,
    pack_vector,
    unpack_vector,
)
from .format import MemoryDocument, parse_memory_markdown

_TOKEN_RE = re.compile(r"[A-Za-z0-9_]+")


class MemorySearchHit(BaseModel):
    """Single FTS5 search hit from the derived memory index."""

    topic: str
    text: str
    file_path: Path
    line_number: int
    score: float


def load_memory_dir(memory_dir: Path) -> list[MemoryDocument]:
    """Load and parse all `*.md` memory files in `memory_dir` (ignoring `.trash/` and dotfiles)."""
    if not memory_dir.is_dir():
        return []
    docs: list[MemoryDocument] = []
    for path in sorted(memory_dir.glob("*.md")):
        if path.name.startswith(".") or not path.is_file():
            continue
        text = path.read_text(encoding="utf-8", errors="replace")
        docs.append(parse_memory_markdown(text, default_topic=path.stem, path=path))
    return docs


def _fts_query(raw: str) -> str:
    """Convert free-text `raw` into a safe FTS5 OR-query of quoted alphanumeric tokens."""
    tokens = _TOKEN_RE.findall(raw)
    if not tokens:
        return ""
    return " OR ".join(f'"{tok}"' for tok in tokens)


class MemoryIndex:
    """Derived, rebuildable SQLite FTS5 + vector index over `~/.pixel/memory/*.md`."""

    def __init__(
        self,
        db_path: Path | str = ":memory:",
        *,
        embedder: Embedder | None = None,
    ) -> None:
        self._db_path = str(db_path)
        if self._db_path != ":memory:":
            Path(self._db_path).parent.mkdir(parents=True, exist_ok=True)
        self._embedder: Embedder = embedder if embedder is not None else LocalHashEmbedder()
        self._lock = threading.RLock()
        self._conn = sqlite3.connect(self._db_path, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._init_schema()

    def _init_schema(self) -> None:
        with self._conn:
            self._conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS entries (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    topic TEXT NOT NULL,
                    file_path TEXT NOT NULL,
                    line_number INTEGER NOT NULL,
                    text TEXT NOT NULL,
                    tags TEXT NOT NULL DEFAULT ''
                );
                CREATE VIRTUAL TABLE IF NOT EXISTS entries_fts USING fts5(
                    topic,
                    text,
                    tags,
                    content='entries',
                    content_rowid='id'
                );
                CREATE TABLE IF NOT EXISTS entries_vec (
                    entry_id INTEGER PRIMARY KEY,
                    vector BLOB NOT NULL
                );
                """
            )

    def rebuild(self, memory_dir: Path) -> int:
        """Reload all `*.md` files from `memory_dir` and rebuild FTS5 + vector tables."""
        docs = load_memory_dir(memory_dir)
        rows: list[tuple[str, str, int, str, str]] = []
        embed_inputs: list[str] = []
        for doc in docs:
            tag_str = " ".join(doc.frontmatter.tags)
            file_str = str(doc.path) if doc.path is not None else ""
            for entry in doc.entries:
                rows.append((entry.topic, file_str, entry.line_number, entry.text, tag_str))
                embed_inputs.append(f"{entry.topic}: {entry.text}")

        vectors = self._embedder.embed(embed_inputs) if embed_inputs else []

        with self._lock, self._conn:
            self._conn.execute("DELETE FROM entries_vec")
            self._conn.execute("DELETE FROM entries")
            vec_rows: list[tuple[int, bytes]] = []
            for row, vec in zip(rows, vectors, strict=True):
                cur = self._conn.execute(
                    "INSERT INTO entries (topic, file_path, line_number, text, tags) "
                    "VALUES (?, ?, ?, ?, ?)",
                    row,
                )
                assert cur.lastrowid is not None
                vec_rows.append((int(cur.lastrowid), pack_vector(vec)))
            if vec_rows:
                self._conn.executemany(
                    "INSERT INTO entries_vec (entry_id, vector) VALUES (?, ?)",
                    vec_rows,
                )
            self._conn.execute("INSERT INTO entries_fts(entries_fts) VALUES('rebuild')")
        return len(rows)

    def search_fts(
        self,
        query: str,
        *,
        limit: int = 10,
        topic: str | None = None,
    ) -> list[MemorySearchHit]:
        """Search indexed memory entries using FTS5 BM25 ranking."""
        fts_expr = _fts_query(query)
        if not fts_expr or limit <= 0:
            return []

        sql = (
            "SELECT e.topic, e.text, e.file_path, e.line_number, "
            "(-bm25(entries_fts)) AS score "
            "FROM entries_fts "
            "JOIN entries e ON e.id = entries_fts.rowid "
            "WHERE entries_fts MATCH ? "
        )
        params: list[object] = [fts_expr]
        if topic is not None:
            sql += "AND e.topic = ? "
            params.append(topic)
        sql += "ORDER BY bm25(entries_fts) ASC LIMIT ?"
        params.append(limit)

        with self._lock:
            rows = self._conn.execute(sql, params).fetchall()
        return [
            MemorySearchHit(
                topic=row["topic"],
                text=row["text"],
                file_path=Path(row["file_path"]),
                line_number=int(row["line_number"]),
                score=float(row["score"]),
            )
            for row in rows
        ]

    def search_vector(
        self,
        query: str,
        *,
        limit: int = 10,
        topic: str | None = None,
    ) -> list[MemorySearchHit]:
        """Search indexed memory entries by embedding cosine similarity."""
        if not query.strip() or limit <= 0:
            return []
        query_vec = self._embedder.embed([query])[0]

        sql = (
            "SELECT e.topic, e.text, e.file_path, e.line_number, v.vector "
            "FROM entries e "
            "JOIN entries_vec v ON v.entry_id = e.id "
        )
        params: list[object] = []
        if topic is not None:
            sql += "WHERE e.topic = ? "
            params.append(topic)

        with self._lock:
            db_rows = self._conn.execute(sql, params).fetchall()
        scored: list[MemorySearchHit] = []
        for row in db_rows:
            sim = cosine_similarity(query_vec, unpack_vector(row["vector"]))
            if sim <= 0.0:
                continue
            scored.append(
                MemorySearchHit(
                    topic=row["topic"],
                    text=row["text"],
                    file_path=Path(row["file_path"]),
                    line_number=int(row["line_number"]),
                    score=float(sim),
                )
            )
        scored.sort(key=lambda h: h.score, reverse=True)
        return scored[:limit]

    def search_hybrid(
        self,
        query: str,
        *,
        limit: int = 10,
        topic: str | None = None,
        rrf_k: int = 60,
    ) -> list[MemorySearchHit]:
        """Combine FTS5 BM25 and vector cosine similarity using Reciprocal Rank Fusion."""
        if not query.strip() or limit <= 0:
            return []

        pool = max(limit * 3, 20)
        fts_hits = self.search_fts(query, limit=pool, topic=topic)
        vec_hits = self.search_vector(query, limit=pool, topic=topic)

        fused_scores: dict[tuple[str, int, str], float] = {}
        best_hit: dict[tuple[str, int, str], MemorySearchHit] = {}

        for rank, hit in enumerate(fts_hits, start=1):
            key = (str(hit.file_path), hit.line_number, hit.text)
            fused_scores[key] = fused_scores.get(key, 0.0) + 1.0 / (rrf_k + rank)
            best_hit[key] = hit

        for rank, hit in enumerate(vec_hits, start=1):
            key = (str(hit.file_path), hit.line_number, hit.text)
            fused_scores[key] = fused_scores.get(key, 0.0) + 1.0 / (rrf_k + rank)
            best_hit.setdefault(key, hit)

        ranked_keys = sorted(fused_scores, key=lambda k: fused_scores[k], reverse=True)
        return [
            best_hit[k].model_copy(update={"score": fused_scores[k]}) for k in ranked_keys[:limit]
        ]

    def close(self) -> None:
        with self._lock:
            self._conn.close()

    def __enter__(self) -> MemoryIndex:
        return self

    def __exit__(self, *_: object) -> None:
        self.close()
