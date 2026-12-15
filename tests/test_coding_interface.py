"""Tests for pixel.coding interface and event models (P1-10)."""

from __future__ import annotations

import asyncio
import unittest
from collections.abc import AsyncIterator
from pathlib import Path

from pydantic import ValidationError

from pixel.coding import CodingBackend, CodingEvent, Diff, TaskHandle


class _DummyBackend:
    async def start_task(
        self,
        repo: Path,
        prompt: str,
        *,
        model: str | None = None,
        agent: str = "build",
    ) -> TaskHandle:
        del prompt, model, agent
        return TaskHandle(task_id="task-1", repo=repo)

    async def events(self, task_id: str) -> AsyncIterator[CodingEvent]:
        yield CodingEvent(type="text", task_id=task_id, text="working")
        yield CodingEvent(type="done", task_id=task_id)

    async def send(self, task_id: str, message: str) -> None:
        del task_id, message

    async def diff(self, task_id: str) -> Diff:
        return Diff(task_id=task_id, files_changed=["hello.py"], insertions=1)

    async def apply(self, task_id: str) -> None:
        del task_id

    async def revert(self, task_id: str) -> None:
        del task_id

    async def cancel(self, task_id: str) -> None:
        del task_id


class CodingInterfaceTests(unittest.TestCase):
    def test_protocol_and_models(self) -> None:
        backend = _DummyBackend()
        self.assertIsInstance(backend, CodingBackend)

        async def _exercise() -> tuple[TaskHandle, list[CodingEvent], Diff]:
            handle = await backend.start_task(Path("."), "Add hello.py")
            collected = [ev async for ev in backend.events(handle.task_id)]
            patch = await backend.diff(handle.task_id)
            return handle, collected, patch

        handle, collected, patch = asyncio.run(_exercise())
        self.assertEqual(handle.status, "running")
        self.assertEqual([e.type for e in collected], ["text", "done"])
        self.assertEqual(patch.files_changed, ["hello.py"])

    def test_rejects_unknown_event_type(self) -> None:
        with self.assertRaises(ValidationError):
            CodingEvent(type="unknown_event", task_id="task-1")  # type: ignore[arg-type]


if __name__ == "__main__":
    unittest.main()
