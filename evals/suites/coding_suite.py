"""15-task coding evaluation sub-suite with hidden tests (P1-19)."""

from __future__ import annotations

import argparse
import asyncio
import json
import subprocess
import sys
import tempfile
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

from pixel.coding import CodingBackend, OpenCodeBackend

CODING_TASKS_PATH = Path(__file__).resolve().parents[1] / "datasets" / "coding_tasks.jsonl"
DEFAULT_REPORT_PATH = Path(__file__).resolve().parents[1] / "reports" / "coding_suite_latest.json"


def load_coding_tasks(path: Path = CODING_TASKS_PATH) -> list[dict[str, Any]]:
    """Load the 15-task coding evaluation dataset from JSONL."""
    lines = path.read_text(encoding="utf-8").splitlines()
    return [json.loads(line) for line in lines if line.strip()]


def _init_temp_repo(repo: Path, files: dict[str, str]) -> None:
    repo.mkdir(parents=True, exist_ok=True)
    subprocess.run(["git", "init", "-q"], cwd=repo, check=True)
    subprocess.run(["git", "config", "user.email", "eval@example.com"], cwd=repo, check=True)
    subprocess.run(["git", "config", "user.name", "Pixel Eval"], cwd=repo, check=True)
    for rel, content in files.items():
        target = repo / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8")
    subprocess.run(["git", "add", "."], cwd=repo, check=True)
    subprocess.run(["git", "commit", "-q", "-m", "init"], cwd=repo, check=True)


def _extract_cost(raw: dict[str, Any]) -> float:
    part = (raw.get("properties") or {}).get("part") if isinstance(raw, dict) else None
    if isinstance(part, dict) and isinstance(part.get("cost"), int | float):
        return float(part["cost"])
    return 0.0


async def _run_one_task(
    case: dict[str, Any],
    backend_factory: Callable[[Path], CodingBackend],
    *,
    task_timeout: float = 120.0,
) -> dict[str, Any]:
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
        repo = Path(tmp) / "repo"
        _init_temp_repo(repo, case["files"])
        backend = backend_factory(repo)

        t0 = time.monotonic()
        cost_usd = 0.0
        target_dir = repo
        try:
            start_fn = getattr(backend, "start", None)
            if callable(start_fn):
                await start_fn(cwd=repo)
            handle = await backend.start_task(repo, case["prompt"])
            target_dir = handle.worktree or repo

            async def _drain() -> float:
                total_c = 0.0
                async for ev in backend.events(handle.task_id):
                    total_c += _extract_cost(ev.raw)
                return total_c

            cost_usd = await asyncio.wait_for(_drain(), timeout=task_timeout)
        finally:
            close_fn = getattr(backend, "close", None)
            if callable(close_fn):
                await close_fn()

        elapsed_s = round(time.monotonic() - t0, 3)

        hidden_test_file = target_dir / "_hidden_eval_test.py"
        hidden_test_file.write_text(case["hidden_tests"], encoding="utf-8")
        proc = subprocess.run(
            [sys.executable, "-m", "pytest", "-q", str(hidden_test_file)],
            cwd=target_dir,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=30,
        )
        passed = proc.returncode == 0
        output = (proc.stdout + ("\n" + proc.stderr if proc.stderr else "")).strip()[:1000]
        return {
            "id": case["id"],
            "passed": passed,
            "elapsed_s": elapsed_s,
            "cost_usd": round(cost_usd, 6),
            "returncode": proc.returncode,
            "output": output,
        }


async def run_coding_suite(
    backend_factory: Callable[[Path], CodingBackend] | None = None,
    *,
    cases: list[dict[str, Any]] | None = None,
    report_path: Path | None = DEFAULT_REPORT_PATH,
    threshold: float = 0.70,
    enforce_threshold: bool = False,
    limit: int | None = None,
    verbose: bool = False,
) -> dict[str, Any]:
    """Run the 15-task coding sub-suite and record pass rate, time, and cost."""
    factory = backend_factory or (
        lambda repo: OpenCodeBackend(
            use_worktrees=True,
            allowed_roots=[repo],
            verify_on_diff=False,
        )
    )
    dataset = cases if cases is not None else load_coding_tasks()
    if limit is not None:
        dataset = dataset[:limit]

    results: list[dict[str, Any]] = []
    for case in dataset:
        res = await _run_one_task(case, factory)
        results.append(res)
        if verbose:
            print(
                f"{res['id']}: passed={res['passed']} "
                f"time={res['elapsed_s']}s cost=${res['cost_usd']:.4f}",
                flush=True,
            )

    total = len(results)
    passed_count = sum(1 for r in results if r["passed"])
    total_time_s = round(sum(r["elapsed_s"] for r in results), 3)
    total_cost_usd = round(sum(r["cost_usd"] for r in results), 6)
    pass_rate = passed_count / total if total else 0.0
    report = {
        "suite": "coding_suite",
        "total": total,
        "passed": passed_count,
        "pass_rate": pass_rate,
        "total_time_s": total_time_s,
        "avg_time_s": round(total_time_s / total, 3) if total else 0.0,
        "total_cost_usd": total_cost_usd,
        "results": results,
    }

    if report_path is not None:
        report_path.parent.mkdir(parents=True, exist_ok=True)
        report_path.write_text(json.dumps(report, indent=2), encoding="utf-8")

    if enforce_threshold and pass_rate < threshold:
        raise AssertionError(f"coding_suite pass rate {pass_rate:.1%} below {threshold:.1%}")
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Run Pixel 15-task coding sub-suite.")
    parser.add_argument("--limit", type=int, default=0, help="Max tasks to run (0 for all 15)")
    args = parser.parse_args()
    summary = asyncio.run(
        run_coding_suite(
            enforce_threshold=True,
            limit=None if args.limit <= 0 else args.limit,
            verbose=True,
        )
    )
    print(
        f"coding_suite: {summary['passed']}/{summary['total']} "
        f"({summary['pass_rate']:.1%}), time={summary['total_time_s']}s, "
        f"cost=${summary['total_cost_usd']:.4f}"
    )
