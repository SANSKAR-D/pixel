"""Tests for memory_facts.jsonl (30 x 3) and memory_recall runner (P2-11)."""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from evals.suites.memory_recall import load_memory_facts, run_memory_recall_eval
from pixel.memory import LocalHashEmbedder


class MemoryRecallEvalTests(unittest.TestCase):
    def test_dataset_has_30_facts_with_3_paraphrases_each(self) -> None:
        cases = load_memory_facts()
        self.assertEqual(len(cases), 30)
        self.assertEqual(len({c["id"] for c in cases}), 30)
        for case in cases:
            self.assertEqual(len(case["paraphrases"]), 3)
            self.assertTrue(all(p.strip() for p in case["paraphrases"]))

    def test_runner_produces_report(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            report_path = Path(tmp) / "memory_recall.json"
            report = run_memory_recall_eval(
                embedder=LocalHashEmbedder(),
                top_k=5,
                report_path=report_path,
                enforce_threshold=False,
            )
            self.assertEqual(report["facts"], 30)
            self.assertEqual(report["total_queries"], 90)
            self.assertGreater(report["recall_rate"], 0.5)
            saved = json.loads(report_path.read_text(encoding="utf-8"))
            self.assertEqual(len(saved["results"]), 90)


if __name__ == "__main__":
    unittest.main()
