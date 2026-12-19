"""Architecture test: no subagent or non-voice core module imports audio modules (P4-08)."""

from __future__ import annotations

import ast
import unittest
from pathlib import Path

SRC_PIXEL = Path(__file__).resolve().parents[1] / "src" / "pixel"
FORBIDDEN_PREFIXES = (
    "pixel.voice",
    "sounddevice",
    "faster_whisper",
    "kokoro",
    "piper",
    "silero_vad",
    "openwakeword",
)
CHECKED_PACKAGES = ("agents", "tools", "coding", "policy", "memory", "hitl", "mcp")


def _imports_in_file(path: Path) -> list[str]:
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    found: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                found.append(alias.name)
        elif isinstance(node, ast.ImportFrom) and node.module:
            found.append(node.module)
    return found


class VoiceArchitectureTests(unittest.TestCase):
    def test_no_subagent_or_core_module_imports_audio(self) -> None:
        violations: list[str] = []
        for pkg in CHECKED_PACKAGES:
            pkg_dir = SRC_PIXEL / pkg
            if not pkg_dir.is_dir():
                continue
            for py_file in sorted(pkg_dir.rglob("*.py")):
                for imp in _imports_in_file(py_file):
                    if (
                        imp == "pixel.voice"
                        or imp.startswith(tuple(f"{p}." for p in FORBIDDEN_PREFIXES))
                        or imp in FORBIDDEN_PREFIXES
                    ):
                        violations.append(f"{py_file.relative_to(SRC_PIXEL)} imports {imp}")
        self.assertEqual(violations, [])


if __name__ == "__main__":
    unittest.main()
