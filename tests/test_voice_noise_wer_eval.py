"""Tests for WER in noise vs quiet eval suite (P5-09)."""

from __future__ import annotations

from pathlib import Path

from evals.suites.voice_noise_wer import run_noise_wer_eval
from pixel.voice import TranscriptSegment


class _EchoSTT:
    def transcribe(self, samples, *, sample_rate: int = 16_000) -> str:
        del samples, sample_rate
        return "check my calendar for today"

    def stream(self, samples, *, sample_rate: int = 16_000):
        del samples, sample_rate
        yield TranscriptSegment(text="check my calendar for today", start_s=0.0, end_s=0.5)


class _DummyTTS:
    def synthesize(self, text: str) -> tuple[list[float], int]:
        del text
        return [0.2] * 16_000, 16_000

    def stream(self, text: str, *, mode: str = "brief"):
        del text, mode
        return iter(())


def test_voice_noise_wer_eval_passes_delta_gate(tmp_path: Path) -> None:
    out = tmp_path / "voice_noise_wer_latest.json"
    cases = [
        {"id": "p1", "text": "check my calendar for today"},
        {"id": "p2", "text": "check my calendar for today"},
    ]
    rep = run_noise_wer_eval(
        stt=_EchoSTT(),
        tts=_DummyTTS(),
        cases=cases,
        audio_dir=None,
        enforce_thresholds=True,
        report_path=out,
    )
    assert out.exists()
    assert rep["wer_delta"] <= 0.05
    assert rep["passed"] is True
