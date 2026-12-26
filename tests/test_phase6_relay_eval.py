"""Tests for Phase 6 Relay, Connector, Sidecar, and Security eval suite (P6-24..P6-28)."""

from __future__ import annotations

from pathlib import Path

from evals.suites.phase6_relay import run_phase6_eval


def test_phase6_relay_eval_passes_gate_thresholds(tmp_path: Path) -> None:
    out = tmp_path / "phase6_relay_latest.json"
    rep = run_phase6_eval(
        total_jobs=15,
        offline_jobs=5,
        disconnects=2,
        photo_uploads=5,
        report_path=out,
        enforce_thresholds=True,
    )
    assert out.exists()
    assert rep["lost_jobs"] == 0
    assert rep["dupe_jobs"] == 0
    assert rep["remaining_blobs"] == 0
    assert rep["security_passed"] is True
    assert rep["sidecar_restarts"] == 10
