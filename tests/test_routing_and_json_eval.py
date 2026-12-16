"""Offline tests for routing accuracy, tool-JSON validity, and wired root_agent (P1-18)."""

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

from evals.suites.core_tasks import load_core_tasks
from evals.suites.routing_and_json import is_valid_tool_call, run_routing_and_json_eval
from pixel.agents import agent as agent_module
from pixel.agents.orchestrator import create_orchestrator
from pixel.config import AgentConfig, PixelConfig


class _StubRoutingJsonLlm(BaseLlm):
    model: str = "stub-routing-json-llm"

    def __init__(self, prompt_to_tool: dict[str, str | None]) -> None:
        super().__init__()
        self._map = prompt_to_tool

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

        tool = self._map.get(last_user)
        if tool and not has_tool_resp:
            args = {"request": last_user} if tool.endswith("_agent") else {}
            if tool == "skill_load":
                args = {"name": "summarize-notes"}
            yield LlmResponse(
                content=types.Content(
                    role="model",
                    parts=[types.Part.from_function_call(name=tool, args=args)],
                )
            )
            return

        yield LlmResponse(content=types.Content(role="model", parts=[types.Part(text="Done")]))


def _stub_tool(name: str):
    def _fn(**kwargs: Any) -> dict[str, Any]:
        """Stub tool."""
        return {"ok": True, "kwargs": kwargs}

    _fn.__name__ = name
    return _fn


class RoutingAndJsonEvalTests(unittest.TestCase):
    def test_root_agent_binds_all_phase1_tools(self) -> None:
        names = {getattr(t, "name", "") for t in agent_module.root_agent.tools}
        self.assertTrue(
            {"research_agent", "coder_agent", "skill_list", "skill_load"}.issubset(names)
        )

    def test_is_valid_tool_call_checks_name_and_json(self) -> None:
        known = {"research_agent", "skill_list"}
        self.assertTrue(is_valid_tool_call("research_agent", {"request": "hi"}, known))
        self.assertFalse(is_valid_tool_call("unknown_tool", {}, known))
        self.assertFalse(is_valid_tool_call("", {}, known))
        self.assertFalse(is_valid_tool_call("skill_list", {"bad": object()}, known))

    def test_run_routing_and_json_eval_offline(self) -> None:
        cases = load_core_tasks()
        prompt_to_tool = {c["prompt"]: c["expected_tool"] for c in cases}
        tools = [
            _stub_tool("research_agent"),
            _stub_tool("coder_agent"),
            _stub_tool("skill_list"),
            _stub_tool("skill_load"),
        ]
        cfg = PixelConfig(agent=AgentConfig(name="orchestrator", model="stub-routing-json-llm"))
        agent = create_orchestrator(config=cfg, tools=tools)
        agent.model = _StubRoutingJsonLlm(prompt_to_tool)

        with tempfile.TemporaryDirectory() as tmp:
            report_path = Path(tmp) / "rj_report.json"
            report = asyncio.run(
                run_routing_and_json_eval(
                    agent=agent,
                    cases=cases,
                    report_path=report_path,
                    enforce_thresholds=True,
                )
            )
            self.assertEqual(report["routing_accuracy"], 1.0)
            self.assertEqual(report["tool_json_validity"], 1.0)
            self.assertGreater(report["total_tool_calls"], 0)
            saved = json.loads(report_path.read_text(encoding="utf-8"))
            self.assertEqual(saved["total_cases"], 50)


if __name__ == "__main__":
    unittest.main()
