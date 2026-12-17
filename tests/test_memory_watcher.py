"""Tests for MemoryWatcher automatic reindex <2s (P2-05)."""

from __future__ import annotations

import tempfile
import threading
import unittest
from pathlib import Path

from pixel.memory import LocalHashEmbedder, MemoryIndex, MemoryWatcher


class MemoryWatcherTests(unittest.TestCase):
    def test_watcher_reindexes_on_file_edit_under_2s(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            mem_dir = Path(tmp) / "memory"
            mem_dir.mkdir()
            notes = mem_dir / "notes.md"
            notes.write_text("- Initial memory fact.\n", encoding="utf-8")

            rebuilt = threading.Event()
            with (
                MemoryIndex(":memory:", embedder=LocalHashEmbedder()) as idx,
                MemoryWatcher(
                    mem_dir,
                    idx,
                    poll_interval=0.1,
                    on_rebuild=lambda _c: rebuilt.set(),
                ),
            ):
                self.assertEqual(len(idx.search_fts("Initial")), 1)
                notes.write_text("- Updated espresso preference.\n", encoding="utf-8")
                self.assertTrue(rebuilt.wait(timeout=1.5), "Watcher did not reindex within 1.5s")
                self.assertEqual(len(idx.search_fts("espresso")), 1)
                self.assertEqual(idx.search_fts("Initial"), [])


if __name__ == "__main__":
    unittest.main()
