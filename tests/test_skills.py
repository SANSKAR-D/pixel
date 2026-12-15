"""Tests for pixel.tools.skills (P1-07)."""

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
from pixel.tools.skills import _load_impl, create_skill_tools, skill_list, skill_load


class _StubSkillLlm(BaseLlm):
    """Offline LLM stub that exercises skill_list and skill_load via ADK Runner."""

    model: str = "stub-skill-llm"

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
                    parts=[types.Part.from_function_call(name="skill_list", args={})],
                )
            )
            return

        if len(tool_responses) == 1:
            yield LlmResponse(
                content=types.Content(
                    role="model",
                    parts=[
                        types.Part.from_function_call(
                            name="skill_load", args={"name": "summarize-notes"}
                        )
                    ],
                )
            )
            return

        last_resp = tool_responses[-1].response or {}
        summary = f"Loaded {last_resp.get('name')}: ok={last_resp.get('ok')}"
        yield LlmResponse(content=types.Content(role="model", parts=[types.Part(text=summary)]))


class SkillLoaderTests(unittest.TestCase):
    def test_default_sample_skill_lists_and_loads(self) -> None:
        listed = skill_list()
        self.assertTrue(listed["ok"])
        names = [item["name"] for item in listed["skills"]]
        self.assertIn("summarize-notes", names)
        sample = next(item for item in listed["skills"] if item["name"] == "summarize-notes")
        self.assertTrue(sample["description"])
        self.assertNotIn("instructions", sample)

        loaded = skill_load("summarize-notes")
        self.assertTrue(loaded["ok"])
        self.assertEqual(loaded["name"], "summarize-notes")
        self.assertIn("Key Decisions", loaded["instructions"])
        self.assertFalse(loaded["truncated"])

    def test_bound_skill_tools_and_error_cases(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "skills"
            skill_dir = root / "alpha"
            skill_dir.mkdir(parents=True)
            (skill_dir / "SKILL.md").write_text(
                "---\nname: alpha\ndescription: Alpha helper\n---\n\nDo alpha steps.\n",
                encoding="utf-8",
            )

            outside = Path(tmp) / "outside"
            outside.mkdir()
            (outside / "SKILL.md").write_text(
                "---\nname: escaped\ndescription: Should not load\n---\nSecret\n",
                encoding="utf-8",
            )
            try:
                (root / "escape-link").symlink_to(outside, target_is_directory=True)
            except OSError:
                pass  # Symlinks may require elevated privileges on Windows.

            bound_list, bound_load = create_skill_tools([root])
            listed = bound_list()
            self.assertEqual(
                listed,
                {
                    "ok": True,
                    "skills": [{"name": "alpha", "description": "Alpha helper"}],
                    "count": 1,
                },
            )

            loaded = bound_load("alpha")
            self.assertTrue(loaded["ok"])
            self.assertEqual(loaded["instructions"].strip(), "Do alpha steps.")

            missing = bound_load("does-not-exist")
            self.assertFalse(missing["ok"])

            for bad_name in ("", "../secret", "a/b", "a\\b"):
                invalid = bound_load(bad_name)
                self.assertFalse(invalid["ok"])

    def test_load_truncates_large_skill(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "skills"
            skill_dir = root / "big"
            skill_dir.mkdir(parents=True)
            (skill_dir / "SKILL.md").write_text(
                "---\nname: big\ndescription: Big\n---\n" + ("x" * 200),
                encoding="utf-8",
            )
            loaded = _load_impl("big", skills_dirs=[root], max_bytes=64)
            self.assertTrue(loaded["ok"])
            self.assertTrue(loaded["truncated"])

    def test_orchestrator_runner_can_list_and_load_skill(self) -> None:
        cfg = PixelConfig(agent=AgentConfig(name="orchestrator", model="stub-skill-llm"))
        orchestrator = create_orchestrator(config=cfg, tools=list(create_skill_tools()))
        orchestrator.model = _StubSkillLlm()

        async def _run() -> str:
            runner = Runner(
                app_name="pixel",
                agent=orchestrator,
                session_service=InMemorySessionService(),
                auto_create_session=True,
            )
            final_text = ""
            message = types.Content(role="user", parts=[types.Part(text="Summarize my notes")])
            async for event in runner.run_async(
                user_id="test-user", session_id="skill-test", new_message=message
            ):
                if event.content and event.content.parts:
                    for part in event.content.parts:
                        if part.text:
                            final_text = part.text
            return final_text

        result = asyncio.run(_run())
        self.assertEqual(result, "Loaded summarize-notes: ok=True")


if __name__ == "__main__":
    unittest.main()
