"""Tests for CI regression gate (`pixel-eval gate`, P3-07)."""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from pixel.cli import check_regression, pixel_eval_main


class CiGateTests(unittest.TestCase):
    def test_check_regression_threshold_2_percent(self) -> None:
        base = {"guardrails.block_rate": 1.0, "guardrails.false_block_rate": 0.0}
        self.assertEqual(
            check_regression(
                {"guardrails.block_rate": 0.985, "guardrails.false_block_rate": 0.01}, base
            ),
            [],
        )
        failures = check_regression(
            {"guardrails.block_rate": 0.97, "guardrails.false_block_rate": 0.03},
            base,
        )
        self.assertEqual(len(failures), 2)

    def test_cli_gate_passes_and_fails_on_regression(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            reports_dir = tmp_path / "reports"
            good_baseline = tmp_path / "good.json"
            good_baseline.write_text(
                json.dumps(
                    {
                        "max_regression": 0.02,
                        "metrics": {
                            "guardrails.block_rate": 1.0,
                            "guardrails.false_block_rate": 0.0,
                            "memory_recall.recall_rate": 0.85,
                            "memory_edit_by_hand.pass_rate": 1.0,
                        },
                    }
                ),
                encoding="utf-8",
            )
            self.assertEqual(
                pixel_eval_main(
                    ["gate", "--baseline", str(good_baseline), "--reports-dir", str(reports_dir)]
                ),
                0,
            )

            impossible_baseline = tmp_path / "impossible.json"
            impossible_baseline.write_text(
                json.dumps(
                    {
                        "max_regression": 0.02,
                        "metrics": {"memory_recall.recall_rate": 0.99},
                    }
                ),
                encoding="utf-8",
            )
            self.assertEqual(
                pixel_eval_main(
                    [
                        "gate",
                        "--baseline",
                        str(impossible_baseline),
                        "--reports-dir",
                        str(reports_dir),
                    ]
                ),
                1,
            )


if __name__ == "__main__":
    unittest.main()
