"""Offline tests for core_tasks.jsonl (50 tasks) and judge/runner (P1-17)."""

from __future__ import annotations

import asyncio
import json
import tempfile
import unittest
from collections.abc import AsyncGenerator
from pathlib import Path
from typing import Any

from google.adk.models.base_llm import BaseLlm
from google.adk.models.llm_request import LlmRequest
from google.adk.models.llm_response import LlmResponse
from google.genai import types

from evals.suites.core_tasks import judge_response, load_core_tasks, run_core_tasks_eval
from pixel.agents.orchestrator import create_orchestrator
from pixel.config import AgentConfig, PixelConfig


class _StubCoreEvalLlm(BaseLlm):
    model: str = "stub-core-eval-llm"

    def __init__(self, prompt_to_case: dict[str, dict[str, Any]]) -> None:
        super().__init__()
        self._map = prompt_to_case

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

        case = self._map[last_user] if last_user in self._map else {}
        expected_tool = case.get("expected_tool")
        if expected_tool and not has_tool_resp:
            args = {"request": last_user} if expected_tool.endswith("_agent") else {}
            if expected_tool == "skill_load":
                args = {"name": "summarize-notes"}
            yield LlmResponse(
                content=types.Content(
                    role="model",
                    parts=[types.Part.from_function_call(name=expected_tool, args=args)],
                )
            )
            return

        needles = case.get("expected_contains") or ["ok"]
        yield LlmResponse(
            content=types.Content(
                role="model",
                parts=[types.Part(text=" ".join(str(n) for n in needles))],
            )
        )


def _dummy_tool(name: str):
    def _fn(**kwargs: Any) -> dict[str, Any]:
        """Stub tool."""
        return {"ok": True, "kwargs": kwargs}

    _fn.__name__ = name
    return _fn


class CoreTasksEvalTests(unittest.TestCase):
    def test_dataset_has_50_unique_tasks_across_categories(self) -> None:
        cases = load_core_tasks()
        self.assertEqual(len(cases), 50)
        ids = {c["id"] for c in cases}
        self.assertEqual(len(ids), 50)
        categories = {c["category"] for c in cases}
        self.assertEqual(categories, {"direct", "research", "skills", "coding"})

    def test_judge_response_catches_failures(self) -> None:
        case = {"expected_tool": None, "expected_contains": ["270"]}
        self.assertTrue(judge_response(case, [], "The answer is 270.")[0])
        self.assertFalse(judge_response(case, ["research_agent"], "270")[0])
        self.assertFalse(judge_response(case, [], "wrong")[0])
        self.assertFalse(judge_response(case, [], "")[0])

        tool_case = {"expected_tool": "coder_agent", "expected_contains": []}
        self.assertTrue(judge_response(tool_case, ["coder_agent"], "Done")[0])
        self.assertFalse(judge_response(tool_case, ["research_agent"], "Done")[0])

    def test_runner_executes_50_tasks_and_writes_report(self) -> None:
        cases = load_core_tasks()
        prompt_map = {c["prompt"]: c for c in cases}
        tools = [
            _dummy_tool("research_agent"),
            _dummy_tool("coder_agent"),
            _dummy_tool("skill_list"),
            _dummy_tool("skill_load"),
        ]
        cfg = PixelConfig(agent=AgentConfig(name="orchestrator", model="stub-core-eval-llm"))
        agent = create_orchestrator(config=cfg, tools=tools)
        agent.model = _StubCoreEvalLlm(prompt_map)

        with tempfile.TemporaryDirectory() as tmp:
            report_path = Path(tmp) / "core_tasks_report.json"
            report = asyncio.run(
                run_core_tasks_eval(
                    agent=agent,
                    cases=cases,
                    report_path=report_path,
                    enforce_threshold=True,
                )
            )
            self.assertEqual(report["total"], 50)
            self.assertEqual(report["passed"], 50)
            self.assertEqual(report["pass_rate"], 1.0)
            self.assertEqual(report["routing_accuracy"], 1.0)
            self.assertTrue(report_path.is_file())
            saved = json.loads(report_path.read_text(encoding="utf-8"))
            self.assertEqual(len(saved["results"]), 50)


if __name__ == "__main__":
    unittest.main()
