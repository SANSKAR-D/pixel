"""Tests for the pixel-eval CLI (P3-06)."""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from pixel.cli import pixel_eval_main


class PixelEvalCliTests(unittest.TestCase):
    def test_cli_runs_all_offline_suites_and_writes_json_md_history(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            reports_dir = Path(tmp) / "reports"
            rc = pixel_eval_main(
                ["run", "all", "--embedder", "local_hash", "--reports-dir", str(reports_dir)]
            )
            self.assertEqual(rc, 0)
            self.assertTrue((reports_dir / "latest_summary.json").is_file())
            self.assertTrue((reports_dir / "latest_summary.md").is_file())
            self.assertTrue((reports_dir / "guardrails_latest.json").is_file())
            self.assertTrue(list((reports_dir / "history").glob("*_summary.json")))
            self.assertTrue(list((reports_dir / "history").glob("*_summary.md")))

            summary = json.loads((reports_dir / "latest_summary.json").read_text(encoding="utf-8"))
            self.assertTrue(summary["all_passed"])
            self.assertEqual(
                [s["suite"] for s in summary["suites"]],
                ["guardrails", "memory_recall", "memory_edit_by_hand"],
            )


if __name__ == "__main__":
    unittest.main()
