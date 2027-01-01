"""Unit tests for the Phase 9 local decision classifier (P9-02)."""

from __future__ import annotations

import json
import time
from pathlib import Path

from pixel.router import TASKS, LocalDecisionModel, stratified_split


def test_stratified_split_is_deterministic_and_disjoint() -> None:
    rows = [
        json.loads(line)
        for line in Path("evals/datasets/phase9_decisions.jsonl")
        .read_text(encoding="utf-8")
        .splitlines()
        if line.strip()
    ]
    train_a, test_a = stratified_split(rows, key="route", test_ratio=0.25, seed=42)
    train_b, test_b = stratified_split(rows, key="route", test_ratio=0.25, seed=42)
    assert [r["id"] for r in train_a] == [r["id"] for r in train_b]
    assert [r["id"] for r in test_a] == [r["id"] for r in test_b]
    assert not ({r["id"] for r in train_a} & {r["id"] for r in test_a})
    assert len(train_a) + len(test_a) == len(rows)


def test_local_decision_model_trains_and_predicts_fast() -> None:
    rows = [
        json.loads(line)
        for line in Path("evals/datasets/phase9_decisions.jsonl")
        .read_text(encoding="utf-8")
        .splitlines()
        if line.strip()
    ]
    train, test = stratified_split(rows, key="route", test_ratio=0.25, seed=42)
    model = LocalDecisionModel(dim=2048)
    model.fit(train)

    t0 = time.perf_counter()
    preds = [model.predict(str(r["text"])) for r in test]
    avg_ms = ((time.perf_counter() - t0) * 1000.0) / len(test)
    assert avg_ms < 20.0
    for pred in preds:
        assert set(pred) == set(TASKS)
    route_acc = sum(1 for g, p in zip(test, preds, strict=True) if p["route"] == g["route"]) / len(
        test
    )
    assert route_acc >= 0.65
