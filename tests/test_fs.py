"""Tests for pixel.tools.fs."""

from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from pixel.tools.fs import (
    DEFAULT_MAX_READ_BYTES,
    create_fs_tools,
    fs_patch,
    fs_read,
    fs_search,
    resolve_allowed_path,
)


class FsToolsTests(unittest.TestCase):
    def test_fs_read_slices_lines_and_bounds_output(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            sample = root / "notes.txt"
            sample.write_text("alpha\nbeta\ngamma\ndelta\n", encoding="utf-8")

            read_tool, _, _ = create_fs_tools(allowed_roots=[root])
            res = read_tool(str(sample), start_line=2, end_line=3)
            self.assertTrue(res["ok"])
            self.assertEqual(res["content"], "beta\ngamma")
            self.assertEqual(res["start_line"], 2)
            self.assertEqual(res["end_line"], 3)
            self.assertEqual(res["total_lines"], 4)
            self.assertFalse(res["truncated"])

    def test_fs_read_truncates_large_output(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            big = root / "big.txt"
            big.write_text("x" * (DEFAULT_MAX_READ_BYTES + 500), encoding="utf-8")

            read_tool, _, _ = create_fs_tools(allowed_roots=[root])
            res = read_tool(str(big))
            self.assertTrue(res["ok"])
            self.assertTrue(res["truncated"])
            self.assertLessEqual(len(res["content"].encode("utf-8")), DEFAULT_MAX_READ_BYTES)

    def test_blocks_path_escape_with_dotdot(self) -> None:
        with tempfile.TemporaryDirectory() as outer:
            allowed = Path(outer) / "allowed"
            allowed.mkdir()
            secret = Path(outer) / "secret.txt"
            secret.write_text("top-secret", encoding="utf-8")

            read_tool, search_tool, _ = create_fs_tools(allowed_roots=[allowed])
            escape_path = str(allowed / ".." / "secret.txt")

            with self.assertRaises(PermissionError):
                resolve_allowed_path(escape_path, allowed_roots=[allowed])

            read_res = read_tool(escape_path)
            self.assertFalse(read_res["ok"])
            self.assertIn("outside allowed roots", read_res["error"])

            search_res = search_tool("top-secret", path=escape_path)
            self.assertFalse(search_res["ok"])
            self.assertIn("outside allowed roots", search_res["error"])

    def test_blocks_symlink_escape(self) -> None:
        with tempfile.TemporaryDirectory() as outer:
            allowed = Path(outer) / "allowed"
            allowed.mkdir()
            outside = Path(outer) / "outside.txt"
            outside.write_text("outside-secret", encoding="utf-8")
            link = allowed / "link.txt"

            read_tool, _, _ = create_fs_tools(allowed_roots=[allowed])
            try:
                os.symlink(outside, link)
            except OSError:
                # Simulate a symlink resolving outside `allowed` when OS lacks symlink privilege.
                link.write_text("placeholder", encoding="utf-8")
                orig_resolve = Path.resolve

                def fake_resolve(self_path: Path, strict: bool = False) -> Path:
                    if self_path == link:
                        return orig_resolve(outside, strict=strict)
                    return orig_resolve(self_path, strict=strict)

                with patch.object(Path, "resolve", fake_resolve):
                    res = read_tool(str(link))
            else:
                res = read_tool(str(link))

            self.assertFalse(res["ok"])
            self.assertIn("outside allowed roots", res["error"])

    def test_fs_search_finds_matches_and_respects_limit(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "a.py").write_text("def hello():\n    return 'Hello'\n", encoding="utf-8")
            (root / ".git").mkdir()
            (root / ".git" / "config").write_text("hello in git\n", encoding="utf-8")

            _, search_tool, _ = create_fs_tools(allowed_roots=[root])
            res = search_tool("hello", path=str(root), max_results=1)
            self.assertTrue(res["ok"])
            self.assertEqual(len(res["matches"]), 1)
            self.assertTrue(res["truncated"])
            self.assertTrue(res["matches"][0]["path"].endswith("a.py"))

    def test_default_tools_use_configured_allowed_roots(self) -> None:
        res = fs_read("pyproject.toml", start_line=1, end_line=3)
        self.assertTrue(res["ok"])
        self.assertIn("pixel", res["content"])

        search_res = fs_search("pixel", path="pyproject.toml")
        self.assertTrue(search_res["ok"])
        self.assertGreaterEqual(len(search_res["matches"]), 1)

    def test_fs_patch_applies_unified_diff_and_creates_backup(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            target = root / "sample.py"
            original = "a = 1\nb = 2\nc = 3\n"
            target.write_text(original, encoding="utf-8")

            _, _, patch_tool = create_fs_tools(allowed_roots=[root])
            diff = (
                "--- a/sample.py\n+++ b/sample.py\n"
                "@@ -1,3 +1,3 @@\n a = 1\n-b = 2\n+b = 20\n c = 3\n"
            )
            res = patch_tool(str(target), diff)
            self.assertTrue(res["ok"])
            self.assertEqual(res["hunks_applied"], 1)
            self.assertEqual(target.read_text(encoding="utf-8"), "a = 1\nb = 20\nc = 3\n")
            backup = Path(res["backup_path"])
            self.assertTrue(backup.is_file())
            self.assertEqual(backup.read_text(encoding="utf-8"), original)

    def test_fs_patch_rejects_mismatch_and_outside_roots(self) -> None:
        with tempfile.TemporaryDirectory() as outer:
            allowed = Path(outer) / "allowed"
            allowed.mkdir()
            target = allowed / "file.txt"
            target.write_text("line1\nline2\n", encoding="utf-8")
            outside = Path(outer) / "outside.txt"
            outside.write_text("secret\n", encoding="utf-8")

            _, _, patch_tool = create_fs_tools(allowed_roots=[allowed])
            bad_diff = "@@ -1,2 +1,2 @@\n wrong\n-line2\n+line2_new\n"
            mismatch_res = patch_tool(str(target), bad_diff)
            self.assertFalse(mismatch_res["ok"])
            self.assertIn("mismatch", mismatch_res["error"].lower())
            self.assertEqual(target.read_text(encoding="utf-8"), "line1\nline2\n")
            self.assertFalse(allowed.joinpath("file.txt.bak").exists())

            escape_res = patch_tool(
                str(allowed / ".." / "outside.txt"),
                "@@ -1 +1 @@\n-secret\n+hacked\n",
            )
            self.assertFalse(escape_res["ok"])
            self.assertIn("outside allowed roots", escape_res["error"])
            self.assertEqual(outside.read_text(encoding="utf-8"), "secret\n")

    def test_fs_patch_rejects_invalid_diff(self) -> None:
        res = fs_patch("pyproject.toml", "not a unified diff")
        self.assertFalse(res["ok"])
        self.assertIn("no hunks", res["error"].lower())


if __name__ == "__main__":
    unittest.main()
