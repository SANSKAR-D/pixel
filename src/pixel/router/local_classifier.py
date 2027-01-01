"""Lightweight local decision classifier (numpy hashed n-grams + logistic regression)."""

from __future__ import annotations

import hashlib
import math
import re
from collections import defaultdict
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

import numpy as np

_TOKEN_RE = re.compile(r"[a-z0-9']+")
TASKS = ("route", "risk", "command_vs_chatter")


def _stable_hash(feature: str, dim: int) -> tuple[int, float]:
    digest = hashlib.blake2b(feature.encode("utf-8"), digest_size=8).digest()
    val = int.from_bytes(digest, "little")
    idx = val % dim
    sign = 1.0 if ((val >> 63) & 1) == 0 else -1.0
    return idx, sign


def extract_features(text: str, *, dim: int = 2048) -> np.ndarray:
    """Hash word (1-2 gram) and char (3-4 gram) features into an L2-normalized vector."""
    low = text.strip().lower()
    tokens = _TOKEN_RE.findall(low)
    counts: dict[str, float] = defaultdict(float)

    for tok in tokens:
        counts[f"w:{tok}"] += 1.0
    for i in range(len(tokens) - 1):
        counts[f"b:{tokens[i]}_{tokens[i + 1]}"] += 1.0

    compact = f" {low} "
    for n in (3, 4):
        for i in range(max(0, len(compact) - n + 1)):
            counts[f"c{n}:{compact[i : i + n]}"] += 0.35

    vec = np.zeros(dim, dtype=np.float32)
    for feat, cnt in counts.items():
        idx, sign = _stable_hash(feat, dim)
        vec[idx] += sign * (1.0 + math.log(cnt))

    norm = float(np.linalg.norm(vec))
    if norm > 0.0:
        vec /= norm
    return vec


def stratified_split(
    rows: Sequence[dict[str, Any]],
    *,
    key: str = "route",
    test_ratio: float = 0.25,
    seed: int = 42,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Deterministically split rows into train and test, preserving `key` distribution."""
    rng = np.random.default_rng(seed)
    buckets: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for row in rows:
        buckets[str(row[key])].append(dict(row))

    train: list[dict[str, Any]] = []
    test: list[dict[str, Any]] = []
    for label in sorted(buckets):
        items = buckets[label]
        order = rng.permutation(len(items))
        n_test = max(1, round(len(items) * test_ratio)) if len(items) > 1 else 0
        test_idx = set(int(i) for i in order[:n_test])
        for idx, item in enumerate(items):
            (test if idx in test_idx else train).append(item)
    return train, test


@dataclass
class _SoftmaxModel:
    classes: list[str]
    weights: np.ndarray  # (dim, num_classes)
    bias: np.ndarray  # (num_classes,)

    def predict(self, x: np.ndarray) -> str:
        logits = x @ self.weights + self.bias
        return self.classes[int(np.argmax(logits))]


def _fit_softmax(
    x_mat: np.ndarray,
    labels: Sequence[str],
    *,
    epochs: int = 160,
    lr: float = 3.5,
    l2: float = 1e-3,
) -> _SoftmaxModel:
    classes = sorted(set(labels))
    label_to_idx = {c: i for i, c in enumerate(classes)}
    y_idx = np.array([label_to_idx[c] for c in labels], dtype=np.int64)
    n, dim = x_mat.shape
    k = len(classes)

    y_onehot = np.zeros((n, k), dtype=np.float32)
    y_onehot[np.arange(n), y_idx] = 1.0

    # Inverse-frequency sample weights reduce dominance of large classes (e.g. direct/T0).
    counts = np.bincount(y_idx, minlength=k).astype(np.float32)
    cls_weights = n / (k * np.maximum(counts, 1.0))
    sample_w = cls_weights[y_idx][:, None]

    weights = np.zeros((dim, k), dtype=np.float32)
    bias = np.zeros(k, dtype=np.float32)

    for _ in range(epochs):
        logits = x_mat @ weights + bias
        logits -= logits.max(axis=1, keepdims=True)
        exp_l = np.exp(logits)
        probs = exp_l / exp_l.sum(axis=1, keepdims=True)
        diff = (probs - y_onehot) * sample_w / float(n)
        weights -= lr * (x_mat.T @ diff + l2 * weights)
        bias -= lr * diff.sum(axis=0)

    return _SoftmaxModel(classes=classes, weights=weights, bias=bias)


class LocalDecisionModel:
    """Predicts `route`, `risk`, and `command_vs_chatter` locally using numpy."""

    def __init__(self, *, dim: int = 2048) -> None:
        self.dim = dim
        self._models: dict[str, _SoftmaxModel] = {}

    def fit(self, rows: Sequence[dict[str, Any]]) -> None:
        """Train one linear softmax head per decision task."""
        x_mat = np.vstack([extract_features(str(r["text"]), dim=self.dim) for r in rows])
        for task in TASKS:
            labels = [str(r[task]) for r in rows]
            self._models[task] = _fit_softmax(x_mat, labels)

    def predict(self, text: str) -> dict[str, str]:
        """Return predicted labels for `route`, `risk`, and `command_vs_chatter`."""
        x = extract_features(text, dim=self.dim)
        return {task: self._models[task].predict(x) for task in TASKS}
