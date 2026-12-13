"""Tests for pixel.config."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from pydantic import ValidationError

from pixel.config import PixelConfig, load_config


class ConfigLoaderTests(unittest.TestCase):
    def test_loads_default_config(self) -> None:
        cfg = load_config()
        self.assertIsInstance(cfg, PixelConfig)
        self.assertEqual(cfg.app.name, "pixel")
        self.assertEqual(cfg.app.host, "127.0.0.1")
        self.assertEqual(cfg.agent.name, "root_agent")
        self.assertEqual(cfg.agent.model, "gemini-3.1-flash-lite")
        self.assertEqual(cfg.telemetry.traces_dir, "traces")
        self.assertEqual(cfg.paths.allowed_roots, ["."])

    def test_partial_override_keeps_defaults(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "custom.yaml"
            path.write_text("agent:\n  model: gemini-2.5-flash\n", encoding="utf-8")
            cfg = load_config(path)
            self.assertEqual(cfg.agent.model, "gemini-2.5-flash")
            self.assertEqual(cfg.app.host, "127.0.0.1")

    def test_empty_yaml_uses_defaults(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "empty.yaml"
            path.write_text("", encoding="utf-8")
            cfg = load_config(path)
            self.assertEqual(cfg, PixelConfig())

    def test_missing_file_raises(self) -> None:
        with self.assertRaises(FileNotFoundError):
            load_config(Path("nonexistent_config_12345.yaml"))

    def test_invalid_type_raises_validation_error(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "bad.yaml"
            path.write_text("paths:\n  allowed_roots: 123\n", encoding="utf-8")
            with self.assertRaises(ValidationError):
                load_config(path)


if __name__ == "__main__":
    unittest.main()
