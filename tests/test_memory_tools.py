"""Tests for mem_add/edit/delete/search tools and soft-delete trash (P2-04)."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from pixel.memory import LocalHashEmbedder, MemoryIndex
from pixel.tools import create_memory_tools


class MemoryToolsTests(unittest.TestCase):
    def test_add_edit_search_and_soft_delete_to_trash(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            mem_dir = Path(tmp) / "memory"
            with MemoryIndex(":memory:", embedder=LocalHashEmbedder()) as idx:
                mem_add, mem_edit, mem_delete, mem_search = create_memory_tools(mem_dir, index=idx)

                bad = mem_add("../escape", "bad")
                self.assertFalse(bad["ok"])

                added = mem_add("preferences", "Drinks black espresso.", tags=["coffee"])
                self.assertTrue(added["ok"])
                self.assertTrue((mem_dir / "preferences.md").is_file())

                found = mem_search("espresso")
                self.assertTrue(found["ok"])
                self.assertEqual(found["count"], 1)
                self.assertEqual(found["hits"][0]["text"], "Drinks black espresso.")

                edited = mem_edit("preferences", "espresso", "Drinks oat flat white.")
                self.assertTrue(edited["ok"])
                self.assertEqual(
                    mem_search("flat white")["hits"][0]["text"], "Drinks oat flat white."
                )

                deleted = mem_delete("preferences", "flat white")
                self.assertTrue(deleted["ok"])
                self.assertEqual(deleted["deleted_count"], 1)
                trash_path = Path(deleted["trash_path"])
                self.assertTrue(trash_path.is_file())
                self.assertIn("Drinks oat flat white.", trash_path.read_text(encoding="utf-8"))
                self.assertEqual(mem_search("flat white")["count"], 0)


if __name__ == "__main__":
    unittest.main()
