"""JSONL trace writer for stage, latency, and token metrics."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from time import perf_counter

from pydantic import BaseModel, Field


class TokenUsage(BaseModel):
    input: int = Field(default=0, ge=0)
    output: int = Field(default=0, ge=0)


class TraceSpan(BaseModel):
    timestamp: str = Field(default_factory=lambda: datetime.now(UTC).isoformat())
    stage: str = Field(min_length=1)
    latency_ms: float = Field(ge=0.0)
    tokens: TokenUsage = Field(default_factory=TokenUsage)


class TraceWriter:
    """Appends structured TraceSpan records to a local JSONL file."""

    def __init__(self, traces_dir: str | Path = "traces", filename: str = "traces.jsonl") -> None:
        self.path = Path(traces_dir) / filename

    def write(
        self,
        stage: str,
        latency_ms: float,
        tokens: TokenUsage | dict[str, int] | None = None,
    ) -> TraceSpan:
        usage = (
            tokens if isinstance(tokens, TokenUsage) else TokenUsage.model_validate(tokens or {})
        )
        span = TraceSpan(stage=stage, latency_ms=round(latency_ms, 3), tokens=usage)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.path.open("a", encoding="utf-8") as f:
            f.write(span.model_dump_json() + "\n")
        return span

    @contextmanager
    def span(
        self,
        stage: str,
        tokens: TokenUsage | dict[str, int] | None = None,
    ) -> Iterator[None]:
        start = perf_counter()
        try:
            yield
        finally:
            elapsed_ms = (perf_counter() - start) * 1000.0
            self.write(stage=stage, latency_ms=elapsed_ms, tokens=tokens)
