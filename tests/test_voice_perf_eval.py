"""Tests for voice_perf.py latency and VRAM benchmark (P4-11)."""

from __future__ import annotations

import json
import tempfile
import unittest
from collections.abc import Sequence
from pathlib import Path

from evals.suites.voice_perf import percentile, run_voice_perf_eval
from pixel.voice import EnergyVad


class _FastWake:
    def score(self, samples: Sequence[float]) -> float:
        del samples
        return 0.1

    def reset(self) -> None:
        return None


class _FastStt:
    def stream(self, samples: Sequence[float], *, sample_rate: int = 16_000):
        del samples, sample_rate
        return iter(())

    def transcribe(self, samples: Sequence[float], *, sample_rate: int = 16_000) -> str:
        del samples, sample_rate
        return "hello"


class _FastTts:
    def synthesize(self, text: str) -> tuple[list[float], int]:
        del text
        return [0.1] * 1600, 16_000

    def stream(self, text: str):
        del text
        return iter(())


class VoicePerfEvalTests(unittest.TestCase):
    def test_percentile_and_perf_report(self) -> None:
        self.assertEqual(percentile([1.0, 2.0, 3.0], 50.0), 2.0)

        with tempfile.TemporaryDirectory() as tmp:
            report_path = Path(tmp) / "perf.json"
            rep = run_voice_perf_eval(
                trials=3,
                wake_detector=_FastWake(),
                vad=EnergyVad(),
                stt=_FastStt(),
                tts=_FastTts(),
                enforce_thresholds=True,
                report_path=report_path,
            )
            self.assertEqual(rep["trials"], 3)
            self.assertLess(rep["p50_s"], 1.5)
            saved = json.loads(report_path.read_text(encoding="utf-8"))
            self.assertEqual(saved["suite"], "voice_perf")


if __name__ == "__main__":
    unittest.main()
