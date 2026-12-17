"""Tests for pixel.memory.indexer (P2-02)."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from pixel.memory import MemoryIndex, load_memory_dir


class MemoryIndexTests(unittest.TestCase):
    def test_load_rebuild_and_fts_search(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            mem_dir = Path(tmp) / "memory"
            mem_dir.mkdir()
            (mem_dir / "preferences.md").write_text(
                "---\ntopic: preferences\ntags: [coffee, setup]\n---\n"
                "- Drinks black espresso every morning.\n"
                "- Prefers dark theme in Neovim.\n",
                encoding="utf-8",
            )
            (mem_dir / "projects.md").write_text(
                "# Projects\n\n- Building Pixel voice assistant in Python.\n",
                encoding="utf-8",
            )
            trash = mem_dir / ".trash"
            trash.mkdir()
            (trash / "old.md").write_text("- Deleted secret.\n", encoding="utf-8")
            (mem_dir / ".hidden.md").write_text("- Ignored dotfile.\n", encoding="utf-8")

            docs = load_memory_dir(mem_dir)
            self.assertEqual([d.frontmatter.topic for d in docs], ["preferences", "projects"])

            db_path = mem_dir / ".index.sqlite"
            with MemoryIndex(db_path) as index:
                count = index.rebuild(mem_dir)
                self.assertEqual(count, 3)

                hits = index.search_fts("espresso morning?")
                self.assertEqual(len(hits), 1)
                self.assertEqual(hits[0].topic, "preferences")
                self.assertIn("espresso", hits[0].text)
                self.assertGreater(hits[0].score, 0.0)

                filtered = index.search_fts("Pixel", topic="preferences")
                self.assertEqual(filtered, [])

                proj_hits = index.search_fts("Pixel", topic="projects")
                self.assertEqual(len(proj_hits), 1)

                # Hand-edit file and rebuild index.
                (mem_dir / "projects.md").write_text(
                    "# Projects\n\n- Migrated Pixel to SQLite FTS5.\n",
                    encoding="utf-8",
                )
                index.rebuild(mem_dir)
                self.assertEqual(index.search_fts("voice"), [])
                self.assertEqual(len(index.search_fts("FTS5")), 1)

    def test_empty_or_punctuation_only_query_returns_empty(self) -> None:
        with MemoryIndex(":memory:") as index:
            self.assertEqual(index.search_fts("??? --- !!!"), [])
            self.assertEqual(index.search_fts("hello", limit=0), [])


if __name__ == "__main__":
    unittest.main()
