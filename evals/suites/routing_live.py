"""Live Gemini routing evaluation for the 5-case dataset (P1-03)."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any

from google.adk.runners import Runner
from google.adk.sessions import InMemorySessionService
from google.genai import types

from pixel.agents.orchestrator import create_orchestrator
from pixel.agents.research import create_research_tool

ROUTING_DATASET_PATH = Path(__file__).resolve().parents[1] / "datasets" / "routing.jsonl"


def load_routing_cases() -> list[dict[str, Any]]:
    lines = ROUTING_DATASET_PATH.read_text(encoding="utf-8").splitlines()
    return [json.loads(line) for line in lines if line.strip()]


async def run_live_routing_eval(threshold: float = 0.9) -> float:
    orchestrator = create_orchestrator(tools=[create_research_tool()])
    cases = load_routing_cases()
    passed = 0
    for case in cases:
        runner = Runner(
            app_name="pixel",
            agent=orchestrator,
            session_service=InMemorySessionService(),
            auto_create_session=True,
        )
        called_tool: str | None = None
        msg = types.Content(role="user", parts=[types.Part(text=case["prompt"])])
        async for event in runner.run_async(
            user_id="eval-user", session_id=f"live-{case['id']}", new_message=msg
        ):
            calls = event.get_function_calls()
            if calls:
                called_tool = calls[0].name
                break
        ok = called_tool == case["expected_tool"]
        passed += int(ok)
        print(f"{case['id']}: expected={case['expected_tool']} actual={called_tool} ok={ok}")

    accuracy = passed / len(cases)
    print(f"Accuracy: {passed}/{len(cases)} ({accuracy:.0%})")
    if accuracy < threshold:
        raise AssertionError(f"Routing accuracy {accuracy:.0%} below threshold {threshold:.0%}")
    return accuracy


if __name__ == "__main__":
    asyncio.run(run_live_routing_eval())
