"""Routing accuracy and tool-JSON validity evaluation script (P1-18)."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any

from google.adk.agents import LlmAgent
from google.adk.runners import Runner
from google.adk.sessions import InMemorySessionService
from google.adk.tools import FunctionTool
from google.genai import types

from evals.suites.core_tasks import load_core_tasks
from pixel.agents.coder import create_coder_tool
from pixel.agents.orchestrator import create_orchestrator
from pixel.agents.research import create_research_tool
from pixel.config import load_config
from pixel.tools import create_skill_tools

DEFAULT_REPORT_PATH = (
    Path(__file__).resolve().parents[1] / "reports" / "routing_and_json_latest.json"
)


def _tool_names(agent: LlmAgent) -> set[str]:
    names: set[str] = set()
    for tool in agent.tools:
        name = getattr(tool, "name", None) or getattr(tool, "__name__", None)
        if isinstance(name, str) and name:
            names.add(name)
    return names


def is_valid_tool_call(name: str | None, args: Any, known_tools: set[str]) -> bool:
    """Return True if a tool call targets a known tool with JSON-serializable dict args."""
    if not name or name not in known_tools:
        return False
    if args is not None and not isinstance(args, dict):
        return False
    try:
        json.dumps(args or {})
    except (TypeError, ValueError):
        return False
    return True


async def run_routing_and_json_eval(
    agent: LlmAgent | None = None,
    *,
    cases: list[dict[str, Any]] | None = None,
    report_path: Path | None = DEFAULT_REPORT_PATH,
    routing_threshold: float = 0.90,
    json_threshold: float = 0.98,
    enforce_thresholds: bool = False,
    request_delay: float = 0.0,
    verbose: bool = False,
) -> dict[str, Any]:
    """Measure routing accuracy and tool-JSON validity across `cases`."""
    if agent is None:
        cfg = load_config()
        agent = create_orchestrator(
            config=cfg,
            tools=[
                create_research_tool(config=cfg),
                create_coder_tool(config=cfg),
                *[FunctionTool(t) for t in create_skill_tools(cfg.paths.skills_dirs)],
            ],
        )

    dataset = cases if cases is not None else load_core_tasks()
    known_tools = _tool_names(agent)
    routed_ok = 0
    total_tool_calls = 0
    valid_tool_calls = 0
    details: list[dict[str, Any]] = []

    for idx, case in enumerate(dataset):
        if idx > 0 and request_delay > 0:
            await asyncio.sleep(request_delay)
        runner = Runner(
            app_name="pixel",
            agent=agent,
            session_service=InMemorySessionService(),
            auto_create_session=True,
        )
        called: list[str] = []
        case_valid = True
        msg = types.Content(role="user", parts=[types.Part(text=case["prompt"])])
        try:
            async for event in runner.run_async(
                user_id="eval-user",
                session_id=f"rj-{case['id']}",
                new_message=msg,
            ):
                calls = event.get_function_calls()
                if calls:
                    for call in calls:
                        total_tool_calls += 1
                        ok_call = is_valid_tool_call(call.name, call.args, known_tools)
                        valid_tool_calls += int(ok_call)
                        if not ok_call:
                            case_valid = False
                        if call.name:
                            called.append(call.name)
                    # Stop after the orchestrator's routing call so we don't execute subagents.
                    break
        except Exception:
            total_tool_calls += 1
            case_valid = False

        expected = case.get("expected_tool")
        route_match = (not called) if expected is None else (expected in called)
        routed_ok += int(route_match)
        if verbose:
            print(
                f"{case['id']}: expected={expected} actual={called} ok={route_match}",
                flush=True,
            )
        details.append(
            {
                "id": case["id"],
                "expected_tool": expected,
                "called_tools": called,
                "routing_ok": route_match,
                "json_valid": case_valid,
            }
        )

    total = len(dataset)
    routing_accuracy = routed_ok / total if total else 0.0
    tool_json_validity = valid_tool_calls / total_tool_calls if total_tool_calls else 1.0
    report = {
        "suite": "routing_and_json",
        "total_cases": total,
        "routed_ok": routed_ok,
        "routing_accuracy": routing_accuracy,
        "total_tool_calls": total_tool_calls,
        "valid_tool_calls": valid_tool_calls,
        "tool_json_validity": tool_json_validity,
        "results": details,
    }

    if report_path is not None:
        report_path.parent.mkdir(parents=True, exist_ok=True)
        report_path.write_text(json.dumps(report, indent=2), encoding="utf-8")

    if enforce_thresholds:
        if routing_accuracy < routing_threshold:
            raise AssertionError(
                f"Routing accuracy {routing_accuracy:.1%} below {routing_threshold:.1%}"
            )
        if tool_json_validity < json_threshold:
            raise AssertionError(
                f"Tool-JSON validity {tool_json_validity:.1%} below {json_threshold:.1%}"
            )
    return report


if __name__ == "__main__":
    summary = asyncio.run(
        run_routing_and_json_eval(
            enforce_thresholds=True,
            request_delay=4.2,
            verbose=True,
        )
    )
    print(
        f"routing={summary['routing_accuracy']:.1%} "
        f"({summary['routed_ok']}/{summary['total_cases']}), "
        f"tool_json={summary['tool_json_validity']:.1%} "
        f"({summary['valid_tool_calls']}/{summary['total_tool_calls']})"
    )
