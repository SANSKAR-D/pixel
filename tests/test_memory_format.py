"""Tests for pixel.memory.format (P2-01)."""

from __future__ import annotations

import unittest
from datetime import UTC, datetime
from pathlib import Path

from pixel.memory import (
    MemoryDocument,
    MemoryEntry,
    MemoryFrontmatter,
    parse_memory_markdown,
    render_memory_markdown,
)


class MemoryFormatTests(unittest.TestCase):
    def test_parse_and_roundtrip_frontmatter_and_bullets(self) -> None:
        raw = (
            "---\n"
            "topic: preferences\n"
            "updated: 2026-12-17T14:30:00Z\n"
            "tags:\n"
            "  - coffee\n"
            "  - editor\n"
            "summary: Daily defaults\n"
            "---\n\n"
            "# Preferences\n\n"
            "- Drinks black coffee.\n"
            "* Uses dark mode.\n"
        )
        doc = parse_memory_markdown(raw)
        self.assertEqual(doc.frontmatter.topic, "preferences")
        self.assertEqual(doc.frontmatter.tags, ["coffee", "editor"])
        self.assertEqual(doc.frontmatter.summary, "Daily defaults")
        self.assertEqual(doc.title, "Preferences")
        self.assertEqual(
            [(e.text, e.line_number) for e in doc.entries],
            [("Drinks black coffee.", 12), ("Uses dark mode.", 13)],
        )

        rendered = render_memory_markdown(doc)
        reparsed = parse_memory_markdown(rendered)
        self.assertEqual(reparsed.frontmatter.topic, "preferences")
        self.assertEqual([e.text for e in reparsed.entries], [e.text for e in doc.entries])

    def test_hand_edited_markdown_without_frontmatter(self) -> None:
        doc = parse_memory_markdown(
            "# Work\n\n- Works on Pixel.\n",
            path=Path("work.md"),
        )
        self.assertEqual(doc.frontmatter.topic, "work")
        self.assertEqual(doc.title, "Work")
        self.assertEqual([e.text for e in doc.entries], ["Works on Pixel."])

    def test_rejects_unterminated_or_invalid_frontmatter(self) -> None:
        with self.assertRaises(ValueError):
            parse_memory_markdown("---\ntopic: broken\n- missing closing fence\n")
        with self.assertRaises(ValueError):
            parse_memory_markdown("---\n- not-a-mapping\n---\n")

    def test_render_fresh_document(self) -> None:
        doc = MemoryDocument(
            frontmatter=MemoryFrontmatter(
                topic="projects",
                updated=datetime(2026, 12, 17, 14, 30, tzinfo=UTC),
            ),
            title="Projects",
            entries=[MemoryEntry(topic="projects", text="Building Pixel.")],
        )
        rendered = render_memory_markdown(doc)
        self.assertIn("topic: projects", rendered)
        self.assertIn("# Projects", rendered)
        self.assertIn("- Building Pixel.", rendered)


if __name__ == "__main__":
    unittest.main()
