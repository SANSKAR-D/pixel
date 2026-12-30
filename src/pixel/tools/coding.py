"""ADK tools wrapping a CodingBackend (`code_task_start/status/send/diff/apply/revert/cancel`)."""

from __future__ import annotations

import asyncio
import contextlib
from collections import deque
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any

from pixel.coding.backend import CodingBackend
from pixel.coding.events import CodingEvent, TaskHandle
from pixel.tools.fs import resolve_allowed_path

MAX_RECENT_EVENTS = 20
MAX_PATCH_CHARS = 16_384
_ACTIVE_TASKS: dict[str, tuple[CodingBackend, _TaskTracker]] = {}


class _TaskTracker:
    """In-memory status and bounded event buffer for active coding tasks."""

    def __init__(self, handle: TaskHandle, prompt: str = "") -> None:
        self.handle = handle
        self.prompt = prompt
        self.events: deque[dict[str, Any]] = deque(maxlen=MAX_RECENT_EVENTS)
        self.files_changed: set[str] = set()
        self.last_text: str = ""
        self.error: str | None = None
        self.drain_task: asyncio.Task[None] | None = None


async def get_task_approval_context(task_id: str) -> dict[str, Any]:
    """Return human-readable summary and unified diff for a coding task approval."""
    entry = _ACTIVE_TASKS.get(task_id)
    if entry is None:
        return {}
    backend, tracker = entry
    ctx: dict[str, Any] = {}
    if tracker.prompt:
        ctx["summary"] = tracker.prompt[:240]
    try:
        diff = await backend.diff(task_id)
    except Exception:
        if tracker.files_changed:
            ctx["files_changed"] = sorted(tracker.files_changed)
        return ctx
    ctx["files_changed"] = diff.files_changed or sorted(tracker.files_changed)
    ctx["insertions"] = diff.insertions
    ctx["deletions"] = diff.deletions
    if diff.patch:
        ctx["diff"] = diff.patch[:MAX_PATCH_CHARS]
    return ctx


def create_coding_tools(
    backend: CodingBackend,
    *,
    allowed_roots: Sequence[str | Path] | None = None,
) -> tuple[Callable[..., Any], ...]:
    """Return the 7 `code_task_*` ADK tools bound to `backend`."""
    trackers: dict[str, _TaskTracker] = {}

    async def _drain_events(task_id: str) -> None:
        tracker = trackers[task_id]
        try:
            async for event in backend.events(task_id):
                _record_event(tracker, event)
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            tracker.handle.status = "error"
            tracker.error = str(exc)

    def _record_event(tracker: _TaskTracker, event: CodingEvent) -> None:
        summary: dict[str, Any] = {"type": event.type}
        if event.text:
            summary["text"] = event.text[:200]
            tracker.last_text = event.text
        if event.tool_name:
            summary["tool"] = event.tool_name
        if event.file_path:
            summary["file"] = event.file_path
            tracker.files_changed.add(event.file_path)
        if event.permission_id:
            summary["permission_id"] = event.permission_id
            summary["permission_kind"] = event.permission_kind
            tracker.handle.status = "waiting_permission"
        if event.type == "done":
            tracker.handle.status = "done"
        elif event.type == "error":
            tracker.handle.status = "error"
            tracker.error = event.error
            summary["error"] = event.error
        tracker.events.append(summary)

    def _start_drain(task_id: str) -> None:
        tracker = trackers[task_id]
        if tracker.drain_task is None or tracker.drain_task.done():
            tracker.drain_task = asyncio.create_task(_drain_events(task_id))

    async def code_task_start(
        repo: str,
        prompt: str,
        model: str = "",
        agent: str = "build",
    ) -> dict[str, Any]:
        """Start a coding task on `repo` with `prompt` in an isolated backend session."""
        if not prompt.strip():
            return {"ok": False, "error": "Prompt must not be empty"}
        try:
            resolved_repo = resolve_allowed_path(repo, allowed_roots=allowed_roots)
        except (PermissionError, OSError, ValueError) as exc:
            return {"ok": False, "error": str(exc)}

        try:
            handle = await backend.start_task(
                resolved_repo,
                prompt,
                model=model.strip() or None,
                agent=agent.strip() or "build",
            )
        except Exception as exc:
            return {"ok": False, "error": str(exc)}

        tracker = _TaskTracker(handle, prompt=prompt.strip())
        trackers[handle.task_id] = tracker
        _ACTIVE_TASKS[handle.task_id] = (backend, tracker)
        _start_drain(handle.task_id)
        return {
            "ok": True,
            "task_id": handle.task_id,
            "status": handle.status,
            "branch": handle.branch,
            "worktree": str(handle.worktree) if handle.worktree else None,
        }

    async def code_task_status(task_id: str) -> dict[str, Any]:
        """Return the current status, changed files, and recent events for `task_id`."""
        tracker = trackers.get(task_id)
        if tracker is None:
            return {"ok": False, "error": f"Unknown task_id: {task_id}"}
        await asyncio.sleep(0)
        return {
            "ok": True,
            "task_id": task_id,
            "status": tracker.handle.status,
            "files_changed": sorted(tracker.files_changed),
            "last_text": tracker.last_text[:1000],
            "error": tracker.error,
            "recent_events": list(tracker.events),
        }

    async def code_task_send(task_id: str, message: str) -> dict[str, Any]:
        """Send a follow-up message or instruction to an existing coding task."""
        tracker = trackers.get(task_id)
        if tracker is None:
            return {"ok": False, "error": f"Unknown task_id: {task_id}"}
        if not message.strip():
            return {"ok": False, "error": "Message must not be empty"}
        try:
            await backend.send(task_id, message)
        except Exception as exc:
            return {"ok": False, "error": str(exc)}
        tracker.handle.status = "running"
        _start_drain(task_id)
        return {"ok": True, "task_id": task_id, "status": tracker.handle.status}

    async def code_task_diff(task_id: str) -> dict[str, Any]:
        """Return the unified diff and file summary produced by `task_id`."""
        if task_id not in trackers:
            return {"ok": False, "error": f"Unknown task_id: {task_id}"}
        try:
            diff = await backend.diff(task_id)
        except Exception as exc:
            return {"ok": False, "error": str(exc)}
        patch = diff.patch[:MAX_PATCH_CHARS]
        truncated = diff.truncated or len(diff.patch) > MAX_PATCH_CHARS
        result: dict[str, Any] = {
            "ok": True,
            "task_id": task_id,
            "files_changed": diff.files_changed,
            "insertions": diff.insertions,
            "deletions": diff.deletions,
            "patch": patch,
            "truncated": truncated,
        }
        if diff.verification is not None:
            result["verification"] = diff.verification.model_dump()
        return result

    async def code_task_apply(task_id: str) -> dict[str, Any]:
        """Apply (merge) `task_id` changes from its worktree into the project (T2)."""
        tracker = trackers.get(task_id)
        if tracker is None:
            return {"ok": False, "error": f"Unknown task_id: {task_id}"}
        try:
            await backend.apply(task_id)
        except Exception as exc:
            return {"ok": False, "error": str(exc)}
        return {"ok": True, "task_id": task_id, "applied": True}

    async def code_task_revert(task_id: str) -> dict[str, Any]:
        """Discard `task_id` changes and remove its isolated worktree."""
        tracker = trackers.get(task_id)
        if tracker is None:
            return {"ok": False, "error": f"Unknown task_id: {task_id}"}
        if tracker.drain_task is not None and not tracker.drain_task.done():
            tracker.drain_task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await tracker.drain_task
        try:
            await backend.revert(task_id)
        except Exception as exc:
            return {"ok": False, "error": str(exc)}
        tracker.handle.status = "cancelled"
        return {"ok": True, "task_id": task_id, "reverted": True}

    async def code_task_cancel(task_id: str) -> dict[str, Any]:
        """Cancel an in-progress coding task."""
        tracker = trackers.get(task_id)
        if tracker is None:
            return {"ok": False, "error": f"Unknown task_id: {task_id}"}
        try:
            await backend.cancel(task_id)
        except Exception as exc:
            return {"ok": False, "error": str(exc)}
        tracker.handle.status = "cancelled"
        return {"ok": True, "task_id": task_id, "cancelled": True}

    return (
        code_task_start,
        code_task_status,
        code_task_send,
        code_task_diff,
        code_task_apply,
        code_task_revert,
        code_task_cancel,
    )
