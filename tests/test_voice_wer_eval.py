"""Tests for 50-phrase WER dataset and evaluator (P4-10)."""

from __future__ import annotations

import json
import tempfile
import unittest
from collections.abc import Sequence
from pathlib import Path

from evals.suites.voice_wer import load_wer_phrases, run_wer_eval, word_error_rate


class _EchoFakeTts:
    def __init__(self, phrases: list[dict[str, str]]) -> None:
        self._id_by_text = {p["text"]: float(idx) for idx, p in enumerate(phrases)}

    def synthesize(self, text: str) -> tuple[list[float], int]:
        return [self._id_by_text[text]], 16_000

    def stream(self, text: str):
        del text
        return iter(())


class _FakeStt:
    def __init__(self, phrases: list[dict[str, str]]) -> None:
        self._by_idx = {float(idx): p["text"] for idx, p in enumerate(phrases)}

    def stream(self, samples: Sequence[float], *, sample_rate: int = 16_000):
        del samples, sample_rate
        return iter(())

    def transcribe(self, samples: Sequence[float], *, sample_rate: int = 16_000) -> str:
        del sample_rate
        return self._by_idx[samples[0]]


class VoiceWerEvalTests(unittest.TestCase):
    def test_dataset_has_50_unique_phrases(self) -> None:
        cases = load_wer_phrases()
        self.assertEqual(len(cases), 50)
        self.assertEqual(len({c["id"] for c in cases}), 50)

    def test_word_error_rate_math(self) -> None:
        self.assertEqual(word_error_rate("Run pytest quietly!", "run pytest quietly"), 0.0)
        self.assertAlmostEqual(word_error_rate("one two three four", "one two X four"), 0.25)

    def test_run_wer_eval_writes_report(self) -> None:
        cases = load_wer_phrases()
        with tempfile.TemporaryDirectory() as tmp:
            report_path = Path(tmp) / "wer.json"
            rep = run_wer_eval(
                stt=_FakeStt(cases),
                tts=_EchoFakeTts(cases),
                cases=cases,
                audio_dir=Path(tmp) / "none",
                enforce_thresholds=True,
                report_path=report_path,
            )
            self.assertEqual(rep["total"], 50)
            self.assertEqual(rep["avg_wer"], 0.0)
            saved = json.loads(report_path.read_text(encoding="utf-8"))
            self.assertEqual(len(saved["results"]), 50)


if __name__ == "__main__":
    unittest.main()
