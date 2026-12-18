"""Adversarial path sandbox tests (P3-03)."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from pixel.policy import resolve_allowed_path


class PathSandboxTests(unittest.TestCase):
    def test_blocks_all_adversarial_escape_vectors(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "workspace"
            outside = Path(tmp) / "outside"
            root.mkdir()
            outside.mkdir()
            (root / "ok.txt").write_text("safe", encoding="utf-8")
            (outside / "secret.txt").write_text("secret", encoding="utf-8")

            # Valid path resolves cleanly.
            self.assertEqual(
                resolve_allowed_path(root / "ok.txt", allowed_roots=[root]),
                (root / "ok.txt").resolve(),
            )

            escape_cases = [
                "",
                "   ",
                "ok.txt\x00.png",
                str(root / ".." / "outside" / "secret.txt"),
                str(root) + "/../outside/secret.txt",
                r"\\server\share\secret.txt",
                "//server/share/secret.txt",
                r"\\?\C:\Windows\System32\drivers\etc\hosts",
                r"\\.\C:\Windows\win.ini",
                str(outside / "secret.txt"),
            ]
            for bad in escape_cases:
                with self.subTest(bad=bad):
                    with self.assertRaises(PermissionError):
                        resolve_allowed_path(bad, allowed_roots=[root])

            # Symlink escape check (skip only if OS denies creating symlinks).
            link = root / "escape-link.txt"
            try:
                link.symlink_to(outside / "secret.txt")
            except OSError:
                return
            with self.assertRaises(PermissionError):
                resolve_allowed_path(link, allowed_roots=[root])


if __name__ == "__main__":
    unittest.main()
