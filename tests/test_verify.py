"""Tests for pixel.coding.verify (P1-15)."""

from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path

from pixel.coding import (
    Diff,
    attach_verification_to_diff,
    detect_verify_commands,
    run_worktree_verification,
)
from pixel.config import PixelConfig, VerificationConfig


class VerifyTests(unittest.TestCase):
    def test_detects_from_config_agents_md_and_fallback(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            wt = Path(tmp)
            (wt / "AGENTS.md").write_text(
                "# Repo\n```sh\nuv run pytest -q\n"
                "uv run ruff check . && uv run ruff format --check .\n```\n",
                encoding="utf-8",
            )
            test_cmd, lint_cmd = detect_verify_commands(wt, config=PixelConfig())
            self.assertEqual(test_cmd, "uv run pytest -q")
            self.assertEqual(lint_cmd, "uv run ruff check .")

            override_cfg = PixelConfig(
                verification=VerificationConfig(
                    test_command="echo custom-test", lint_command="echo lint"
                )
            )
            self.assertEqual(
                detect_verify_commands(wt, config=override_cfg),
                ("echo custom-test", "echo lint"),
            )

        with tempfile.TemporaryDirectory() as tmp2:
            wt2 = Path(tmp2)
            (wt2 / "package.json").write_text('{"scripts":{"test":"vitest"}}', encoding="utf-8")
            self.assertEqual(detect_verify_commands(wt2, config=PixelConfig()), ("npm test", None))

    def test_runs_verification_and_attaches_to_diff(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            wt = Path(tmp)
            pass_cfg = PixelConfig(
                verification=VerificationConfig(
                    test_command=f'"{sys.executable}" -c "print(\'tests ok\')"',
                    lint_command=f'"{sys.executable}" -c "print(\'lint ok\')"',
                )
            )
            res = run_worktree_verification(wt, config=pass_cfg)
            self.assertTrue(res.ok)
            self.assertEqual(len(res.checks), 2)
            self.assertIn("tests ok", res.checks[0].output)

            diff = attach_verification_to_diff(
                Diff(task_id="t-1", files_changed=["a.py"]),
                wt,
                config=pass_cfg,
            )
            self.assertIsNotNone(diff.verification)
            assert diff.verification is not None
            self.assertTrue(diff.verification.ok)

            fail_cfg = PixelConfig(
                verification=VerificationConfig(
                    test_command=f'"{sys.executable}" -c "import sys; sys.exit(1)"'
                )
            )
            fail_res = run_worktree_verification(wt, config=fail_cfg)
            self.assertFalse(fail_res.ok)
            self.assertEqual(fail_res.checks[0].returncode, 1)


if __name__ == "__main__":
    unittest.main()
