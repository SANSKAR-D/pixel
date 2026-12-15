"""Protocol definition for pluggable coding backends (e.g., OpenCode)."""

from __future__ import annotations

from collections.abc import AsyncIterator
from pathlib import Path
from typing import Protocol, runtime_checkable

from .events import CodingEvent, Diff, TaskHandle


@runtime_checkable
class CodingBackend(Protocol):
    """Abstract interface for running isolated coding tasks."""

    async def start_task(
        self,
        repo: Path,
        prompt: str,
        *,
        model: str | None = None,
        agent: str = "build",
    ) -> TaskHandle:
        """Start a new coding task for `repo` and return its handle."""
        ...

    def events(self, task_id: str) -> AsyncIterator[CodingEvent]:
        """Yield normalized `CodingEvent` items for `task_id`."""
        ...

    async def send(self, task_id: str, message: str) -> None:
        """Send a follow-up message or permission/user reply to `task_id`."""
        ...

    async def diff(self, task_id: str) -> Diff:
        """Return the current diff produced by `task_id`."""
        ...

    async def apply(self, task_id: str) -> None:
        """Apply `task_id` changes from its worktree back into the project."""
        ...

    async def revert(self, task_id: str) -> None:
        """Discard `task_id` changes and clean up its worktree."""
        ...

    async def cancel(self, task_id: str) -> None:
        """Abort an in-progress coding task."""
        ...
