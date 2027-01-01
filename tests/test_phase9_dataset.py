"""Tests for P9-01 Phase 9 labeled decisions dataset."""

from __future__ import annotations

import collections
import json
from pathlib import Path

from scripts.export_phase9_decisions import (
    DEFAULT_OUT,
    VALID_KINDS,
    VALID_RISKS,
    VALID_ROUTES,
    build_decisions,
)


def test_phase9_dataset_file_schema_and_coverage() -> None:
    assert DEFAULT_OUT.exists(), "Run scripts/export_phase9_decisions.py first"
    rows = [
        json.loads(line)
        for line in DEFAULT_OUT.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    assert 200 <= len(rows) <= 300

    seen_texts: set[str] = set()
    routes: collections.Counter[str] = collections.Counter()
    risks: collections.Counter[str] = collections.Counter()
    kinds: collections.Counter[str] = collections.Counter()

    for row in rows:
        assert row["text"].strip()
        key = " ".join(row["text"].lower().split())
        assert key not in seen_texts
        seen_texts.add(key)
        assert row["route"] in VALID_ROUTES
        assert row["risk"] in VALID_RISKS
        assert row["command_vs_chatter"] in VALID_KINDS
        routes[row["route"]] += 1
        risks[row["risk"]] += 1
        kinds[row["command_vs_chatter"]] += 1

    # Every label class must be present for stratified train/test splitting.
    assert set(routes) == VALID_ROUTES
    assert set(risks) == VALID_RISKS
    assert set(kinds) == VALID_KINDS


def test_build_decisions_respects_limit() -> None:
    rows = build_decisions(Path("evals/datasets"), limit=220)
    assert len(rows) == 220
