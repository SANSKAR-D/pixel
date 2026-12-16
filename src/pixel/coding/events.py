"""Event, handle, and diff models for Pixel's CodingBackend interface."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, Field

CodingEventType = Literal[
    "text",
    "tool_use",
    "file_changed",
    "permission_request",
    "done",
    "error",
]

TaskStatus = Literal["running", "waiting_permission", "done", "cancelled", "error"]


class CodingEvent(BaseModel):
    """Normalized event emitted by a CodingBackend during a coding task."""

    type: CodingEventType
    task_id: str
    timestamp: datetime = Field(default_factory=lambda: datetime.now(UTC))
    text: str | None = None
    tool_name: str | None = None
    tool_args: dict[str, Any] = Field(default_factory=dict)
    file_path: str | None = None
    permission_id: str | None = None
    permission_kind: str | None = None
    error: str | None = None
    raw: dict[str, Any] = Field(default_factory=dict)


class TaskHandle(BaseModel):
    """Reference to an active or completed coding task."""

    task_id: str
    repo: Path
    worktree: Path | None = None
    branch: str | None = None
    session_id: str | None = None
    status: TaskStatus = "running"


class VerificationCheck(BaseModel):
    """Result of a single verification command (test or lint) run in a worktree."""

    kind: Literal["test", "lint"]
    command: str
    ok: bool
    returncode: int
    output: str = ""
    truncated: bool = False


class VerificationResult(BaseModel):
    """Aggregated Pixel-run verification outcome attached to a `Diff`."""

    ok: bool
    checks: list[VerificationCheck] = Field(default_factory=list)
    summary: str = ""


class Diff(BaseModel):
    """Unified diff and summary produced for a coding task."""

    task_id: str
    patch: str = ""
    files_changed: list[str] = Field(default_factory=list)
    insertions: int = 0
    deletions: int = 0
    truncated: bool = False
    verification: VerificationResult | None = None
