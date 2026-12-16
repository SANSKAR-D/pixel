"""Offline tests for the 15-task coding sub-suite (P1-19)."""

from __future__ import annotations

import asyncio
import json
import tempfile
import unittest
from collections.abc import AsyncIterator
from pathlib import Path

from evals.suites.coding_suite import load_coding_tasks, run_coding_suite
from pixel.coding import CodingEvent, Diff, TaskHandle


class _StubSuiteBackend:
    def __init__(self, repo: Path) -> None:
        self._repo = repo

    async def start_task(
        self,
        repo: Path,
        prompt: str,
        *,
        model: str | None = None,
        agent: str = "build",
    ) -> TaskHandle:
        del model, agent
        if "calc.py" in prompt:
            (repo / "calc.py").write_text(
                "def add(a, b):\n    return a + b\n\ndef multiply(a, b):\n    return a * b\n",
                encoding="utf-8",
            )
        return TaskHandle(task_id="t-1", repo=repo)

    async def events(self, task_id: str) -> AsyncIterator[CodingEvent]:
        yield CodingEvent(
            type="done",
            task_id=task_id,
            raw={"properties": {"part": {"cost": 0.0125}}},
        )

    async def send(self, task_id: str, message: str) -> None:
        del task_id, message

    async def diff(self, task_id: str) -> Diff:
        return Diff(task_id=task_id)

    async def apply(self, task_id: str) -> None:
        del task_id

    async def revert(self, task_id: str) -> None:
        del task_id

    async def cancel(self, task_id: str) -> None:
        del task_id


class CodingSuiteEvalTests(unittest.TestCase):
    def test_dataset_has_15_unique_tasks(self) -> None:
        cases = load_coding_tasks()
        self.assertEqual(len(cases), 15)
        self.assertEqual(len({c["id"] for c in cases}), 15)
        for case in cases:
            self.assertTrue(case["files"])
            self.assertIn("def test_", case["hidden_tests"])

    def test_run_coding_suite_runs_hidden_tests_and_records_metrics(self) -> None:
        cases = load_coding_tasks()[:2]
        with tempfile.TemporaryDirectory() as tmp:
            report_path = Path(tmp) / "coding_report.json"
            report = asyncio.run(
                run_coding_suite(
                    backend_factory=_StubSuiteBackend,
                    cases=cases,
                    report_path=report_path,
                    enforce_threshold=False,
                )
            )
            self.assertEqual(report["total"], 2)
            self.assertEqual(report["passed"], 1)
            self.assertEqual(report["pass_rate"], 0.5)
            self.assertAlmostEqual(report["total_cost_usd"], 0.025)
            self.assertTrue(report_path.is_file())
            saved = json.loads(report_path.read_text(encoding="utf-8"))
            self.assertEqual(len(saved["results"]), 2)


if __name__ == "__main__":
    unittest.main()
