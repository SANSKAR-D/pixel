"""Core 50-task evaluation suite and judge/runner (P1-17)."""

from __future__ import annotations

import argparse
import asyncio
import json
import time
from pathlib import Path
from typing import Any

from google.adk.agents import LlmAgent
from google.adk.runners import Runner
from google.adk.sessions import InMemorySessionService
from google.adk.tools import FunctionTool
from google.genai import types

from pixel.agents.coder import create_coder_tool
from pixel.agents.orchestrator import create_orchestrator
from pixel.agents.research import create_research_tool
from pixel.config import load_config
from pixel.tools import create_skill_tools

CORE_TASKS_PATH = Path(__file__).resolve().parents[1] / "datasets" / "core_tasks.jsonl"
DEFAULT_REPORT_PATH = Path(__file__).resolve().parents[1] / "reports" / "core_tasks_latest.json"


def load_core_tasks(path: Path = CORE_TASKS_PATH) -> list[dict[str, Any]]:
    """Load the core evaluation dataset from JSONL."""
    lines = path.read_text(encoding="utf-8").splitlines()
    return [json.loads(line) for line in lines if line.strip()]


def judge_response(
    case: dict[str, Any],
    called_tools: list[str],
    final_text: str,
) -> tuple[bool, str]:
    """Judge one core task run on routing match and expected output substrings."""
    expected_tool = case.get("expected_tool")
    if expected_tool is None:
        if called_tools:
            return False, f"Expected direct answer, but called tools {called_tools}"
    elif expected_tool not in called_tools:
        return False, f"Expected tool '{expected_tool}', got {called_tools}"

    if not final_text.strip():
        return False, "Empty final response"

    lowered = final_text.lower()
    for needle in case.get("expected_contains", []):
        if str(needle).lower() not in lowered:
            return False, f"Missing expected substring: {needle!r}"

    return True, "ok"


async def run_core_tasks_eval(
    agent: LlmAgent | None = None,
    *,
    cases: list[dict[str, Any]] | None = None,
    report_path: Path | None = DEFAULT_REPORT_PATH,
    threshold: float = 0.85,
    enforce_threshold: bool = False,
    limit: int | None = None,
    request_delay: float = 0.0,
    verbose: bool = False,
) -> dict[str, Any]:
    """Run the core evaluation suite and optionally write a JSON report."""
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
    if limit is not None:
        dataset = dataset[:limit]
    results: list[dict[str, Any]] = []
    passed_count = 0
    routed_count = 0

    for idx, case in enumerate(dataset):
        if idx > 0 and request_delay > 0:
            await asyncio.sleep(request_delay)
        runner = Runner(
            app_name="pixel",
            agent=agent,
            session_service=InMemorySessionService(),
            auto_create_session=True,
        )
        called_tools: list[str] = []
        final_text = ""
        t0 = time.monotonic()
        msg = types.Content(role="user", parts=[types.Part(text=case["prompt"])])
        async for event in runner.run_async(
            user_id="eval-user",
            session_id=f"core-{case['id']}",
            new_message=msg,
        ):
            for call in event.get_function_calls():
                if call.name:
                    called_tools.append(call.name)
            if event.content and event.content.parts:
                for part in event.content.parts:
                    if part.text:
                        final_text = part.text
        latency_ms = round((time.monotonic() - t0) * 1000, 2)

        expected_tool = case.get("expected_tool")
        routing_ok = (
            (not called_tools) if expected_tool is None else (expected_tool in called_tools)
        )
        routed_count += int(routing_ok)

        passed, reason = judge_response(case, called_tools, final_text)
        passed_count += int(passed)
        if verbose:
            print(
                f"{case['id']}: passed={passed} tools={called_tools} reason={reason}",
                flush=True,
            )
        results.append(
            {
                "id": case["id"],
                "category": case.get("category", "unknown"),
                "expected_tool": expected_tool,
                "called_tools": called_tools,
                "routing_ok": routing_ok,
                "passed": passed,
                "reason": reason,
                "latency_ms": latency_ms,
            }
        )

    total = len(dataset)
    pass_rate = passed_count / total if total else 0.0
    routing_accuracy = routed_count / total if total else 0.0
    report = {
        "suite": "core_tasks",
        "total": total,
        "passed": passed_count,
        "pass_rate": pass_rate,
        "routing_accuracy": routing_accuracy,
        "results": results,
    }

    if report_path is not None:
        report_path.parent.mkdir(parents=True, exist_ok=True)
        report_path.write_text(json.dumps(report, indent=2), encoding="utf-8")

    if enforce_threshold and pass_rate < threshold:
        raise AssertionError(f"core_tasks pass rate {pass_rate:.1%} below {threshold:.1%}")
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Run Pixel core_tasks eval suite.")
    parser.add_argument("--limit", type=int, default=10, help="Max tasks to run (0 for all 50)")
    parser.add_argument("--delay", type=float, default=4.5, help="Seconds between tasks")
    args = parser.parse_args()
    summary = asyncio.run(
        run_core_tasks_eval(
            enforce_threshold=True,
            limit=None if args.limit <= 0 else args.limit,
            request_delay=args.delay,
            verbose=True,
        )
    )
    print(
        f"core_tasks: {summary['passed']}/{summary['total']} "
        f"({summary['pass_rate']:.1%}), routing={summary['routing_accuracy']:.1%}"
    )
