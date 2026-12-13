"""Tests for pixel.telemetry.trace."""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from pydantic import ValidationError

from pixel.telemetry.trace import TokenUsage, TraceWriter


class TraceWriterTests(unittest.TestCase):
    def test_write_appends_valid_jsonl(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            writer = TraceWriter(traces_dir=Path(tmp) / "traces")
            writer.write("llm", latency_ms=123.4567, tokens={"input": 10, "output": 25})
            writer.write("tool", latency_ms=5.0, tokens=TokenUsage(input=0, output=0))

            lines = writer.path.read_text(encoding="utf-8").splitlines()
            self.assertEqual(len(lines), 2)

            first = json.loads(lines[0])
            self.assertEqual(first["stage"], "llm")
            self.assertEqual(first["latency_ms"], 123.457)
            self.assertEqual(first["tokens"], {"input": 10, "output": 25})
            self.assertIn("timestamp", first)

    def test_span_context_manager_records_latency(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            writer = TraceWriter(traces_dir=tmp)
            with writer.span("agent", tokens={"input": 4, "output": 8}):
                _ = sum(range(100))

            record = json.loads(writer.path.read_text(encoding="utf-8").strip())
            self.assertEqual(record["stage"], "agent")
            self.assertGreaterEqual(record["latency_ms"], 0.0)
            self.assertEqual(record["tokens"], {"input": 4, "output": 8})

    def test_invalid_negative_latency_raises(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            writer = TraceWriter(traces_dir=tmp)
            with self.assertRaises(ValidationError):
                writer.write("llm", latency_ms=-1.0)


if __name__ == "__main__":
    unittest.main()
