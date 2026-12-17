"""Tests for the 10-trial edit-by-hand memory evaluation (P2-12)."""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from evals.suites.memory_edit_by_hand import run_edit_by_hand_eval
from pixel.memory import LocalHashEmbedder


class MemoryEditByHandEvalTests(unittest.TestCase):
    def test_edit_by_hand_10_trials_pass(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            report_path = Path(tmp) / "edit_by_hand.json"
            report = run_edit_by_hand_eval(
                embedder=LocalHashEmbedder(),
                report_path=report_path,
                enforce_threshold=True,
            )
            self.assertEqual(report["total"], 10)
            self.assertEqual(report["passed"], 10)
            self.assertEqual(report["pass_rate"], 1.0)
            saved = json.loads(report_path.read_text(encoding="utf-8"))
            self.assertEqual(len(saved["results"]), 10)


if __name__ == "__main__":
    unittest.main()
