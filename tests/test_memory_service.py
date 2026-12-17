"""Tests for PixelMemoryService and per-turn top-k injection (P2-06)."""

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
from google.genai import types

from pixel.agents.orchestrator import create_orchestrator
from pixel.config import AgentConfig, PixelConfig
from pixel.memory import (
    LocalHashEmbedder,
    MemorySearchHit,
    PixelMemoryService,
    format_top_k_memories,
    make_memory_before_model_callback,
)


class _InspectSystemPromptLlm(BaseLlm):
    model: str = "stub-mem-llm"
    seen_system: list[str] = []

    async def generate_content_async(
        self, llm_request: LlmRequest, stream: bool = False
    ) -> AsyncGenerator[LlmResponse]:
        del stream
        self.seen_system.append(str(llm_request.config.system_instruction or ""))
        yield LlmResponse(content=types.Content(role="model", parts=[types.Part(text="OK")]))


class MemoryServiceTests(unittest.TestCase):
    def test_token_cap_formatting(self) -> None:
        hits = [
            MemorySearchHit(
                topic="prefs",
                text="A" * 35,
                file_path=Path("prefs.md"),
                line_number=i,
                score=1.0,
            )
            for i in range(1, 10)
        ]
        formatted = format_top_k_memories(hits, max_tokens=25)  # ~100 chars
        self.assertLessEqual(len(formatted), 100)
        self.assertEqual(len(formatted.splitlines()), 2)

    def test_service_search_and_before_model_injection(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            mem_dir = Path(tmp) / "memory"
            mem_dir.mkdir()
            (mem_dir / "prefs.md").write_text(
                "- Drinks black espresso every morning.\n",
                encoding="utf-8",
            )
            svc = PixelMemoryService(mem_dir, embedder=LocalHashEmbedder(), top_k=3)

            async def _run() -> None:
                resp = await svc.search_memory(
                    app_name="pixel",
                    user_id="u1",
                    query="espresso",
                )
                self.assertEqual(len(resp.memories), 1)
                self.assertIn("espresso", resp.memories[0].content.parts[0].text)

                cfg = PixelConfig(agent=AgentConfig(name="orchestrator", model="stub-mem-llm"))
                agent = create_orchestrator(config=cfg)
                llm = _InspectSystemPromptLlm()
                agent.model = llm
                agent.before_model_callback = make_memory_before_model_callback(
                    svc.index, top_k=3, max_tokens=200
                )

                runner = Runner(
                    app_name="pixel",
                    agent=agent,
                    session_service=InMemorySessionService(),
                    memory_service=svc,
                    auto_create_session=True,
                )
                msg = types.Content(
                    role="user", parts=[types.Part(text="What espresso do I drink?")]
                )
                async for _ev in runner.run_async(
                    user_id="u1", session_id="s-mem", new_message=msg
                ):
                    pass

                self.assertTrue(llm.seen_system)
                self.assertIn("[Long-term Memory]", llm.seen_system[0])
                self.assertIn("Drinks black espresso every morning.", llm.seen_system[0])

            asyncio.run(_run())
            svc.index.close()


if __name__ == "__main__":
    unittest.main()
