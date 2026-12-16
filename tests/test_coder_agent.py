"""Tests for coder_agent, code_task_* tools, and T2 apply guard (P1-14)."""

from __future__ import annotations

import asyncio
import tempfile
import unittest
from collections.abc import AsyncGenerator, AsyncIterator
from pathlib import Path
from typing import Any

from google.adk.models.base_llm import BaseLlm
from google.adk.models.llm_request import LlmRequest
from google.adk.models.llm_response import LlmResponse
from google.adk.runners import Runner
from google.adk.sessions import InMemorySessionService
from google.adk.tools.agent_tool import AgentTool
from google.genai import types

from pixel.agents.coder import create_coder_agent, create_coder_tool
from pixel.coding import CodingEvent, Diff, TaskHandle
from pixel.config import AgentConfig, PathsConfig, PixelConfig
from pixel.policy import get_tool_tier
from pixel.tools import create_coding_tools


class _FakeCodingBackend:
    def __init__(self) -> None:
        self.applied: list[str] = []
        self.reverted: list[str] = []
        self.cancelled: list[str] = []
        self.sent: list[tuple[str, str]] = []

    async def start_task(
        self,
        repo: Path,
        prompt: str,
        *,
        model: str | None = None,
        agent: str = "build",
    ) -> TaskHandle:
        del prompt, model, agent
        return TaskHandle(task_id="t-1", repo=repo, branch="pixel/t-1")

    async def events(self, task_id: str) -> AsyncIterator[CodingEvent]:
        yield CodingEvent(type="file_changed", task_id=task_id, file_path="hello.py")
        yield CodingEvent(type="text", task_id=task_id, text="Done editing")
        yield CodingEvent(type="done", task_id=task_id)

    async def send(self, task_id: str, message: str) -> None:
        self.sent.append((task_id, message))

    async def diff(self, task_id: str) -> Diff:
        return Diff(
            task_id=task_id,
            patch="+print('hi')",
            files_changed=["hello.py"],
            insertions=1,
        )

    async def apply(self, task_id: str) -> None:
        self.applied.append(task_id)

    async def revert(self, task_id: str) -> None:
        self.reverted.append(task_id)

    async def cancel(self, task_id: str) -> None:
        self.cancelled.append(task_id)


class _StubApplyLlm(BaseLlm):
    model: str = "stub-coder-llm"

    async def generate_content_async(
        self, llm_request: LlmRequest, stream: bool = False
    ) -> AsyncGenerator[LlmResponse]:
        del stream
        tool_responses = [
            part.function_response
            for content in llm_request.contents
            for part in (content.parts or [])
            if part.function_response is not None
        ]
        if not tool_responses:
            yield LlmResponse(
                content=types.Content(
                    role="model",
                    parts=[
                        types.Part.from_function_call(
                            name="code_task_start",
                            args={"repo": ".", "prompt": "Add hello.py"},
                        )
                    ],
                )
            )
            return

        if len(tool_responses) == 1:
            yield LlmResponse(
                content=types.Content(
                    role="model",
                    parts=[
                        types.Part.from_function_call(
                            name="code_task_apply",
                            args={"task_id": "t-1"},
                        )
                    ],
                )
            )
            return

        resp = tool_responses[-1].response or {}
        yield LlmResponse(
            content=types.Content(
                role="model",
                parts=[
                    types.Part(
                        text=f"applied={resp.get('applied', False)} "
                        f"requires_approval={resp.get('requires_approval', False)}"
                    )
                ],
            )
        )


class CoderAgentTests(unittest.TestCase):
    def test_coding_tools_lifecycle_and_allowed_roots(self) -> None:
        backend = _FakeCodingBackend()
        with tempfile.TemporaryDirectory() as tmp:
            allowed = Path(tmp) / "allowed"
            outside = Path(tmp) / "outside"
            allowed.mkdir()
            outside.mkdir()

            (
                start_fn,
                status_fn,
                send_fn,
                diff_fn,
                apply_fn,
                revert_fn,
                cancel_fn,
            ) = create_coding_tools(backend, allowed_roots=[allowed])

            async def _exercise() -> None:
                bad = await start_fn(str(outside), "Do work")
                self.assertFalse(bad["ok"])

                started = await start_fn(str(allowed), "Do work")
                self.assertTrue(started["ok"])
                self.assertEqual(started["task_id"], "t-1")

                status = await status_fn("t-1")
                self.assertTrue(status["ok"])
                self.assertEqual(status["status"], "done")
                self.assertEqual(status["files_changed"], ["hello.py"])

                sent = await send_fn("t-1", "Add tests")
                self.assertTrue(sent["ok"])

                diff = await diff_fn("t-1")
                self.assertTrue(diff["ok"])
                self.assertIn("+print('hi')", diff["patch"])

                applied = await apply_fn("t-1")
                self.assertTrue(applied["ok"])

                cancelled = await cancel_fn("t-1")
                self.assertTrue(cancelled["ok"])

                reverted = await revert_fn("t-1")
                self.assertTrue(reverted["ok"])

            asyncio.run(_exercise())
            self.assertEqual(backend.applied, ["t-1"])
            self.assertEqual(backend.cancelled, ["t-1"])
            self.assertEqual(backend.reverted, ["t-1"])
            self.assertEqual(backend.sent, [("t-1", "Add tests")])

    def test_apply_is_marked_t2_and_blocked_without_approval(self) -> None:
        self.assertEqual(get_tool_tier("code_task_apply"), "T2")

        for approved, expected_text, expected_applied in (
            (False, "applied=False requires_approval=True", []),
            (True, "applied=True requires_approval=False", ["t-1"]),
        ):
            with self.subTest(approved=approved):
                backend = _FakeCodingBackend()
                cfg = PixelConfig(
                    agent=AgentConfig(name="coder", model="stub-coder-llm"),
                    paths=PathsConfig(allowed_roots=["."]),
                )
                handler = (lambda _name, _args: True) if approved else None
                agent = create_coder_agent(
                    config=cfg,
                    backend=backend,
                    approval_handler=handler,
                    include_fs_tools=False,
                )
                agent.model = _StubApplyLlm()

                async def _run(target_agent: Any) -> str:
                    runner = Runner(
                        app_name="pixel",
                        agent=target_agent,
                        session_service=InMemorySessionService(),
                        auto_create_session=True,
                    )
                    final_text = ""
                    msg = types.Content(role="user", parts=[types.Part(text="Add hello.py")])
                    async for event in runner.run_async(
                        user_id="test-user", session_id="coder-t2", new_message=msg
                    ):
                        if event.content and event.content.parts:
                            for part in event.content.parts:
                                if part.text:
                                    final_text = part.text
                    return final_text

                out = asyncio.run(_run(agent))
                self.assertEqual(out, expected_text)
                self.assertEqual(backend.applied, expected_applied)

    def test_wraps_coder_agent_as_agent_tool(self) -> None:
        tool = create_coder_tool(backend=_FakeCodingBackend())
        self.assertIsInstance(tool, AgentTool)
        self.assertEqual(tool.name, "coder_agent")


if __name__ == "__main__":
    unittest.main()
