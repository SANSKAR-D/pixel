# Pixel Memory File Format Specification (P2-01)

Long-term memory is stored as human-editable Markdown files under `~/.pixel/memory/*.md` (one file per topic). The Markdown files are the **source of truth**; SQLite FTS5 and vector indexes are derived and rebuildable.

## File Layout

- Location: `~/.pixel/memory/<topic>.md`
- Soft-deleted entries/files: `~/.pixel/memory/.trash/`
- Never store secrets, API keys, passwords, or tokens in memory files.

## Structure

Each file has optional YAML frontmatter followed by an optional `# Title` heading and bulleted facts:

```markdown
---
topic: preferences
updated: 2026-12-17T14:30:00Z
tags: [coffee, editor]
summary: Personal preferences and daily defaults
---

# Preferences

- Drinks black coffee in the morning.
- Prefers dark mode and Vim keybindings.
```

### Rules
1. **Frontmatter (`--- ... ---`):**
   - `topic` (`str`): topic identifier (defaults to the filename stem if omitted).
   - `updated` (`datetime`, optional): ISO-8601 UTC timestamp of the last edit.
   - `tags` (`list[str]`, optional): topic-level tags.
   - `summary` (`str`, optional): short description of the file.
2. **Bullets (`- ` or `* `):**
   - Each top-level bullet is one atomic memory fact (`MemoryEntry`), so users can add, edit, or delete facts in any text editor without managing synthetic IDs.
   - Blank lines and comments are ignored by the parser; `line_number` (1-based) identifies each entry's position in the file.
