"""Tests for memory_agent and remember/forget intents (P2-07)."""

from __future__ import annotations

import asyncio
import tempfile
import unittest
from collections.abc import AsyncGenerator
from pathlib import Path

from google.adk.models.base_llm import BaseLlm
from google.adk.models.llm_request import LlmRequest
from google.adk.models.llm_response import LlmResponse
from google.adk.runners import Runner
from google.adk.sessions import InMemorySessionService
from google.adk.tools.agent_tool import AgentTool
from google.genai import types

from pixel.agents.memory import create_memory_agent, create_memory_tool
from pixel.config import AgentConfig, PixelConfig
from pixel.memory import LocalHashEmbedder, MemoryIndex


class _StubMemoryIntentLlm(BaseLlm):
    model: str = "stub-memory-intent-llm"

    async def generate_content_async(
        self, llm_request: LlmRequest, stream: bool = False
    ) -> AsyncGenerator[LlmResponse]:
        del stream
        last_user = ""
        has_tool_resp = False
        for content in reversed(llm_request.contents):
            if any(p.function_response is not None for p in (content.parts or [])):
                has_tool_resp = True
                break
            if content.role == "user" and content.parts:
                last_user = "".join(p.text or "" for p in content.parts)
                break

        if not has_tool_resp:
            if "remember" in last_user.lower():
                part = types.Part.from_function_call(
                    name="mem_add",
                    args={"topic": "preferences", "fact": "Prefers green tea."},
                )
            elif "forget" in last_user.lower():
                part = types.Part.from_function_call(
                    name="mem_delete",
                    args={"topic": "preferences", "text_or_query": "green tea"},
                )
            else:
                part = types.Part.from_function_call(name="mem_search", args={"query": last_user})
            yield LlmResponse(content=types.Content(role="model", parts=[part]))
            return

        yield LlmResponse(content=types.Content(role="model", parts=[types.Part(text="Done.")]))


class MemoryAgentTests(unittest.TestCase):
    def test_remember_and_forget_intents(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            mem_dir = Path(tmp) / "memory"
            with MemoryIndex(":memory:", embedder=LocalHashEmbedder()) as idx:
                cfg = PixelConfig(agent=AgentConfig(name="memory_agent", model="stub"))
                agent = create_memory_agent(
                    config=cfg,
                    memory_dir=mem_dir,
                    index=idx,
                    embedder=LocalHashEmbedder(),
                )
                agent.model = _StubMemoryIntentLlm()

                async def _ask(prompt: str, sid: str) -> str:
                    runner = Runner(
                        app_name="pixel",
                        agent=agent,
                        session_service=InMemorySessionService(),
                        auto_create_session=True,
                    )
                    out = ""
                    msg = types.Content(role="user", parts=[types.Part(text=prompt)])
                    async for ev in runner.run_async(user_id="u1", session_id=sid, new_message=msg):
                        if ev.content and ev.content.parts:
                            for p in ev.content.parts:
                                if p.text:
                                    out = p.text
                    return out

                self.assertEqual(asyncio.run(_ask("Remember I prefer green tea", "s1")), "Done.")
                self.assertEqual(len(idx.search_fts("green tea")), 1)

                self.assertEqual(asyncio.run(_ask("Forget green tea", "s2")), "Done.")
                self.assertEqual(idx.search_fts("green tea"), [])
                self.assertTrue(list((mem_dir / ".trash").glob("preferences.*.md")))

    def test_wraps_memory_agent_as_agent_tool(self) -> None:
        tool = create_memory_tool(embedder=LocalHashEmbedder())
        self.assertIsInstance(tool, AgentTool)
        self.assertEqual(tool.name, "memory_agent")


if __name__ == "__main__":
    unittest.main()
