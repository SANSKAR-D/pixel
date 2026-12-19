"""Tests for FasterWhisperSTT wrapper (P4-04)."""

from __future__ import annotations

import unittest
from types import SimpleNamespace
from typing import Any

from pixel.voice import FasterWhisperSTT, SpeechToText


class _FakeWhisperModel:
    def transcribe(
        self,
        audio: Any,
        *,
        language: str | None = "en",
        beam_size: int = 1,
        vad_filter: bool = False,
    ) -> tuple[list[Any], dict[str, Any]]:
        del audio, language, beam_size, vad_filter
        return (
            [
                SimpleNamespace(text=" Hello Pixel, ", start=0.0, end=0.8),
                SimpleNamespace(text="check git status.", start=0.8, end=1.9),
            ],
            {},
        )


class VoiceSttTests(unittest.TestCase):
    def test_streams_and_joins_segments(self) -> None:
        stt = FasterWhisperSTT(model=_FakeWhisperModel())
        self.assertIsInstance(stt, SpeechToText)
        self.assertEqual(stt.transcribe([]), "")

        segs = list(stt.stream([0.0, 0.1, -0.1]))
        self.assertEqual([s.text for s in segs], ["Hello Pixel,", "check git status."])
        self.assertEqual(segs[0].start, 0.0)
        self.assertEqual(segs[1].end, 1.9)
        self.assertEqual(stt.transcribe([0.0, 0.1]), "Hello Pixel, check git status.")


if __name__ == "__main__":
    unittest.main()
