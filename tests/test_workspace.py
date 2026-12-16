"""Tests for pixel.coding.workspace (P1-12)."""

from __future__ import annotations

import subprocess
import tempfile
import unittest
from pathlib import Path

from pixel.coding import (
    apply_worktree,
    create_worktree,
    diff_worktree,
    revert_worktree,
)


def _init_repo(path: Path) -> None:
    path.mkdir(parents=True, exist_ok=True)
    subprocess.run(["git", "init", "-q"], cwd=path, check=True)
    subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=path, check=True)
    subprocess.run(["git", "config", "user.name", "Test User"], cwd=path, check=True)
    (path / "app.py").write_text("print('v1')\n", encoding="utf-8")
    subprocess.run(["git", "add", "app.py"], cwd=path, check=True)
    subprocess.run(["git", "commit", "-q", "-m", "init"], cwd=path, check=True)


class WorkspaceTests(unittest.TestCase):
    def test_create_diff_apply_worktree(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp) / "repo"
            _init_repo(repo)

            info = create_worktree(repo, "task 1", allowed_roots=[repo])
            self.assertEqual(info.branch, "pixel/task-1")
            self.assertTrue(info.worktree.is_dir())
            self.assertTrue(info.worktree.resolve().is_relative_to(repo.resolve()))

            # Modify tracked file and create a new untracked file inside the worktree.
            (info.worktree / "app.py").write_text("print('v2')\n", encoding="utf-8")
            (info.worktree / "new_mod.py").write_text("x = 1\n", encoding="utf-8")

            # Original checkout stays untouched.
            self.assertEqual((repo / "app.py").read_text(encoding="utf-8"), "print('v1')\n")
            self.assertFalse((repo / "new_mod.py").exists())

            diff = diff_worktree(info)
            self.assertEqual(sorted(diff.files_changed), ["app.py", "new_mod.py"])
            self.assertIn("+print('v2')", diff.patch)
            self.assertIn("+x = 1", diff.patch)
            self.assertEqual(diff.insertions, 2)
            self.assertEqual(diff.deletions, 1)

            apply_worktree(info)
            self.assertEqual((repo / "app.py").read_text(encoding="utf-8"), "print('v2')\n")
            self.assertEqual((repo / "new_mod.py").read_text(encoding="utf-8"), "x = 1\n")
            self.assertFalse(info.worktree.exists())

            branches = subprocess.run(
                ["git", "branch", "--list", info.branch],
                cwd=repo,
                capture_output=True,
                text=True,
                check=True,
            ).stdout.strip()
            self.assertEqual(branches, "")

    def test_revert_worktree_discards_changes_and_deletes_branch(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp) / "repo"
            _init_repo(repo)

            info = create_worktree(repo, "revert-me", allowed_roots=[repo])
            (info.worktree / "app.py").write_text("broken\n", encoding="utf-8")

            revert_worktree(info)
            self.assertFalse(info.worktree.exists())
            self.assertEqual((repo / "app.py").read_text(encoding="utf-8"), "print('v1')\n")
            branches = subprocess.run(
                ["git", "branch", "--list", info.branch],
                cwd=repo,
                capture_output=True,
                text=True,
                check=True,
            ).stdout.strip()
            self.assertEqual(branches, "")

    def test_rejects_outside_allowed_roots(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp) / "repo"
            other = Path(tmp) / "other"
            other.mkdir()
            _init_repo(repo)

            with self.assertRaises(PermissionError):
                create_worktree(repo, "t1", allowed_roots=[other])

            with self.assertRaises(PermissionError):
                create_worktree(repo, "t2", allowed_roots=[repo], worktree_root=other)


if __name__ == "__main__":
    unittest.main()
