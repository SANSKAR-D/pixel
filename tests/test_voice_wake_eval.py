"""Tests for voice_wake.py FA/miss evaluator (P4-09)."""

from __future__ import annotations

import json
import tempfile
import unittest
from collections.abc import Sequence
from pathlib import Path

from evals.suites.voice_wake import evaluate_wake_clips, write_wav_mono_f32


class _FakeWakeWavDetector:
    def score(self, samples: Sequence[float]) -> float:
        peak = max((abs(s) for s in samples), default=0.0)
        return 0.9 if peak > 0.3 else 0.05

    def reset(self) -> None:
        return None


class VoiceWakeEvalTests(unittest.TestCase):
    def test_evaluates_positive_and_ambient_wavs(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            pos_dir = root / "positive"
            amb_dir = root / "ambient"
            write_wav_mono_f32(pos_dir / "p1.wav", [0.5] * 1280, sample_rate=16_000)
            write_wav_mono_f32(pos_dir / "p2.wav", [0.5] * 1280, sample_rate=16_000)
            write_wav_mono_f32(amb_dir / "a1.wav", [0.01] * 16_000, sample_rate=16_000)

            report_path = root / "wake_report.json"
            rep = evaluate_wake_clips(
                pos_dir,
                amb_dir,
                detector=_FakeWakeWavDetector(),
                enforce_thresholds=True,
                report_path=report_path,
            )
            self.assertEqual(rep["positive_clips"], 2)
            self.assertEqual(rep["misses"], 0)
            self.assertEqual(rep["false_accepts"], 0)
            self.assertEqual(rep["fa_per_hour"], 0.0)
            saved = json.loads(report_path.read_text(encoding="utf-8"))
            self.assertEqual(saved["suite"], "voice_wake")


if __name__ == "__main__":
    unittest.main()
