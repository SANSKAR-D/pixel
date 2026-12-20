"""Tests for the voice_bargein eval suite (P5-08)."""

from __future__ import annotations

from pathlib import Path

from evals.suites.voice_bargein import run_bargein_eval


def test_voice_bargein_eval_passes_gate_thresholds(tmp_path: Path) -> None:
    out = tmp_path / "voice_bargein_latest.json"
    rep = run_bargein_eval(
        interrupt_trials=5,
        impostor_trials=5,
        self_trigger_minutes=0.05,
        output_path=out,
        enforce_thresholds=True,
    )
    assert out.exists()
    assert rep["interrupt_within_300ms_rate"] >= 0.95
    assert rep["impostor_reject_rate"] >= 0.95
    assert rep["self_triggers"] == 0
