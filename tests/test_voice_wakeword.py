"""Tests for custom openWakeWord detector, listener, and threshold tuner (P4-03)."""

from __future__ import annotations

import unittest
from typing import Any

from pixel.config import load_config
from pixel.voice import (
    OpenWakeWordDetector,
    WakeWordDetector,
    WakeWordListener,
    tune_wakeword_threshold,
)


class _FakeOwwModel:
    def __init__(self, scores: list[float]) -> None:
        self._scores = list(scores)
        self.reset_count = 0

    def predict(self, frame: Any) -> dict[str, float]:
        del frame
        val = self._scores.pop(0) if self._scores else 0.0
        return {"Pixel": val}

    def reset(self) -> None:
        self.reset_count += 1


class VoiceWakeWordTests(unittest.TestCase):
    def test_config_points_to_custom_pixel_model(self) -> None:
        cfg = load_config()
        self.assertEqual(cfg.voice.wakeword_model, "models/wakeword/Pixel.onnx")

    def test_detector_listener_threshold_and_cooldown(self) -> None:
        fake = _FakeOwwModel([0.2, 0.85, 0.9, 0.92])
        detector = OpenWakeWordDetector(model=fake)
        self.assertIsInstance(detector, WakeWordDetector)
        listener = WakeWordListener(detector, threshold=0.5, cooldown_ms=1000)

        self.assertIsNone(listener.process_frame([0.0] * 16, now=1.0))
        hit = listener.process_frame([0.1] * 16, now=1.5)
        self.assertIsNotNone(hit)
        assert hit is not None
        self.assertEqual(hit.phrase, "pixel")
        self.assertAlmostEqual(hit.score, 0.85)
        self.assertEqual(fake.reset_count, 1)

        # Within 1000ms cooldown -> suppressed.
        self.assertIsNone(listener.process_frame([0.1] * 16, now=2.0))
        # Outside cooldown -> fires again.
        hit2 = listener.process_frame([0.1] * 16, now=2.6)
        self.assertIsNotNone(hit2)

    def test_tune_wakeword_threshold(self) -> None:
        pos = [0.6, 0.75, 0.9, 0.95]
        neg = [0.05, 0.1, 0.2, 0.35, 0.4]
        thresh, stats = tune_wakeword_threshold(pos, neg, target_fa_rate=0.05)
        self.assertGreaterEqual(thresh, 0.41)
        self.assertLessEqual(thresh, 0.6)
        self.assertEqual(stats["recall"], 1.0)
        self.assertEqual(stats["fa_rate"], 0.0)


if __name__ == "__main__":
    unittest.main()
