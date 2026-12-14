"""Routing tests for orchestrator delegation (P1-03)."""

from __future__ import annotations

import asyncio
import json
import unittest
from collections.abc import AsyncGenerator
from pathlib import Path
from typing import Any

from google.adk.agents import LlmAgent
from google.adk.models.base_llm import BaseLlm
from google.adk.models.llm_request import LlmRequest
from google.adk.models.llm_response import LlmResponse
from google.adk.runners import Runner
from google.adk.sessions import InMemorySessionService
from google.adk.tools.agent_tool import AgentTool
from google.genai import types

from pixel.agents.orchestrator import ORCHESTRATOR_INSTRUCTION, create_orchestrator
from pixel.config import AgentConfig, PixelConfig

ROUTING_DATASET_PATH = Path(__file__).resolve().parents[1] / "evals" / "datasets" / "routing.jsonl"


def _load_routing_cases() -> list[dict[str, Any]]:
    lines = ROUTING_DATASET_PATH.read_text(encoding="utf-8").splitlines()
    return [json.loads(line) for line in lines if line.strip()]


class _StubRoutingLlm(BaseLlm):
    """Offline LLM stub that simulates ADK routing based on the user prompt."""

    model: str = "stub-routing-llm"

    async def generate_content_async(
        self, llm_request: LlmRequest, stream: bool = False
    ) -> AsyncGenerator[LlmResponse]:
        del stream
        last_user = ""
        has_tool_response = False
        for content in reversed(llm_request.contents):
            if any(part.function_response is not None for part in (content.parts or [])):
                has_tool_response = True
                break
            if content.role == "user" and content.parts:
                last_user = "".join(p.text or "" for p in content.parts)
                break

        if has_tool_response:
            yield LlmResponse(
                content=types.Content(
                    role="model", parts=[types.Part(text="Summarized research result.")]
                )
            )
            return

        needs_research = any(
            kw in last_user.lower() for kw in ("search", "latest", "current", "recent", "news")
        )
        if needs_research and "research_agent" in llm_request.tools_dict:
            part = types.Part.from_function_call(name="research_agent", args={"request": last_user})
        else:
            part = types.Part(text="Direct answer.")
        yield LlmResponse(content=types.Content(role="model", parts=[part]))


async def _run_case(agent: LlmAgent, prompt: str, session_id: str) -> str | None:
    runner = Runner(
        app_name="pixel",
        agent=agent,
        session_service=InMemorySessionService(),
        auto_create_session=True,
    )
    called_tool: str | None = None
    message = types.Content(role="user", parts=[types.Part(text=prompt)])
    async for event in runner.run_async(
        user_id="test-user", session_id=session_id, new_message=message
    ):
        calls = event.get_function_calls()
        if calls:
            called_tool = calls[0].name
            break
    return called_tool


class OrchestratorRoutingTests(unittest.TestCase):
    def test_routing_dataset_has_five_mixed_cases(self) -> None:
        cases = _load_routing_cases()
        self.assertEqual(len(cases), 5)
        expected_tools = {c["expected_tool"] for c in cases}
        self.assertEqual(expected_tools, {None, "research_agent"})

    def test_orchestrator_prompt_includes_delegation_rules(self) -> None:
        self.assertIn("research_agent", ORCHESTRATOR_INSTRUCTION)
        self.assertIn("Answer directly", ORCHESTRATOR_INSTRUCTION)

    def test_five_routing_cases_via_adk_runner(self) -> None:
        def stub_research(request: str) -> str:
            """Stub research_agent tool."""
            return f"Research summary for: {request}"

        stub_llm = _StubRoutingLlm()
        subagent = LlmAgent(
            name="research_agent",
            model=stub_llm,
            description="Web research specialist.",
            instruction="Use web search.",
            tools=[stub_research],
        )
        orchestrator = create_orchestrator(
            config=PixelConfig(agent=AgentConfig(name="root_agent", model="gemini-3.1-flash-lite")),
            tools=[AgentTool(agent=subagent)],
        )
        orchestrator.model = stub_llm

        for case in _load_routing_cases():
            with self.subTest(case=case["id"]):
                actual = asyncio.run(_run_case(orchestrator, case["prompt"], case["id"]))
                self.assertEqual(actual, case["expected_tool"])


if __name__ == "__main__":
    unittest.main()
