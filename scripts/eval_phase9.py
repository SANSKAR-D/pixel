"""Phase 9 benchmark: local numpy classifier vs Gemini Flash baseline (P9-02..P9-04)."""

from __future__ import annotations

import argparse
import json
import os
import statistics
import time
from pathlib import Path
from typing import Any

from dotenv import load_dotenv
from google import genai
from google.genai import types

from pixel.config import load_config
from pixel.router import TASKS, LocalDecisionModel, stratified_split

DATASET_PATH = Path("evals/datasets/phase9_decisions.jsonl")
REPORT_JSON = Path("evals/reports/phase9_decision_latest.json")
REPORT_MD = Path("evals/reports/phase9_decision_latest.md")

# Approximate Gemini 3.1 Flash Lite pricing ($ / 1M tokens) for relative cost estimation.
INPUT_USD_PER_1M = 0.075
OUTPUT_USD_PER_1M = 0.30

_SYSTEM_PROMPT = (
    "Classify the user message for the Pixel personal assistant.\n"
    "Return ONLY JSON with keys:\n"
    '- "route": one of ["direct", "research_agent", "coder_agent", '
    '"memory_agent", "device_agent", "games_agent", "skill"]\n'
    '- "risk": one of ["T0", "T1", "T2"] '
    "(T0=read/answer, T1=reversible write/device/memory save, "
    "T2=destructive/code edit/shell/injection)\n"
    '- "command_vs_chatter": one of ["command", "chatter"]'
)


def _percentile(values: list[float], p: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    idx = min(len(ordered) - 1, max(0, round((p / 100.0) * (len(ordered) - 1))))
    return round(ordered[idx], 3)


def _score_predictions(
    gold: list[dict[str, Any]],
    preds: list[dict[str, str]],
    latencies_ms: list[float],
) -> dict[str, Any]:
    n = len(gold)
    task_acc: dict[str, float] = {}
    exact = 0
    for g, p in zip(gold, preds, strict=True):
        if all(p.get(t) == g.get(t) for t in TASKS):
            exact += 1
    for t in TASKS:
        hits = sum(1 for g, p in zip(gold, preds, strict=True) if p.get(t) == g.get(t))
        task_acc[t] = round(hits / n, 4) if n else 0.0
    return {
        "count": n,
        "accuracy": task_acc,
        "exact_match": round(exact / n, 4) if n else 0.0,
        "mean_accuracy": round(statistics.mean(task_acc.values()), 4) if task_acc else 0.0,
        "latency_p50_ms": _percentile(latencies_ms, 50),
        "latency_p95_ms": _percentile(latencies_ms, 95),
    }


def _eval_local(
    train: list[dict[str, Any]],
    test: list[dict[str, Any]],
) -> dict[str, Any]:
    t0 = time.perf_counter()
    model = LocalDecisionModel(dim=2048)
    model.fit(train)
    train_ms = round((time.perf_counter() - t0) * 1000.0, 2)

    preds: list[dict[str, str]] = []
    latencies: list[float] = []
    for row in test:
        s = time.perf_counter()
        preds.append(model.predict(str(row["text"])))
        latencies.append((time.perf_counter() - s) * 1000.0)

    metrics = _score_predictions(test, preds, latencies)
    metrics["train_ms"] = train_ms
    metrics["cost_per_1k_usd"] = 0.0
    return metrics


def _eval_gemini(
    test: list[dict[str, Any]],
    *,
    model_name: str,
    max_calls: int | None = None,
) -> dict[str, Any]:
    api_key = os.environ.get("GEMINI_API_KEY", "").strip()
    if not api_key:
        return {"error": "GEMINI_API_KEY not set", "count": 0}

    subset = test[:max_calls] if max_calls is not None else test
    client = genai.Client(api_key=api_key)
    preds: list[dict[str, str]] = []
    gold_done: list[dict[str, Any]] = []
    latencies: list[float] = []
    in_tokens = 0
    out_tokens = 0
    errors = 0

    for row in subset:
        s = time.perf_counter()
        try:
            resp = client.models.generate_content(
                model=model_name,
                contents=str(row["text"]),
                config=types.GenerateContentConfig(
                    system_instruction=_SYSTEM_PROMPT,
                    response_mime_type="application/json",
                    temperature=0.0,
                ),
            )
            elapsed = (time.perf_counter() - s) * 1000.0
            parsed = json.loads((resp.text or "{}").strip())
            preds.append(
                {
                    "route": str(parsed.get("route", "")),
                    "risk": str(parsed.get("risk", "")),
                    "command_vs_chatter": str(parsed.get("command_vs_chatter", "")),
                }
            )
            gold_done.append(row)
            latencies.append(elapsed)
            usage = getattr(resp, "usage_metadata", None)
            if usage is not None:
                in_tokens += int(getattr(usage, "prompt_token_count", 0) or 0)
                out_tokens += int(getattr(usage, "candidates_token_count", 0) or 0)
        except Exception as exc:
            errors += 1
            if "429" in str(exc) or "RESOURCE_EXHAUSTED" in str(exc):
                print(f"[gemini] stopped at {len(gold_done)}/{len(subset)} due to quota: 429")
                break

    metrics = _score_predictions(gold_done, preds, latencies)
    metrics["model"] = model_name
    metrics["errors"] = errors
    metrics["input_tokens"] = in_tokens
    metrics["output_tokens"] = out_tokens
    if gold_done:
        total_usd = (in_tokens / 1_000_000) * INPUT_USD_PER_1M + (
            out_tokens / 1_000_000
        ) * OUTPUT_USD_PER_1M
        metrics["cost_per_1k_usd"] = round((total_usd / len(gold_done)) * 1000.0, 4)
    else:
        metrics["cost_per_1k_usd"] = 0.0
    return metrics


def _decide(local: dict[str, Any], gemini: dict[str, Any]) -> dict[str, Any]:
    if not gemini.get("count"):
        return {
            "adopt_local": False,
            "reason": "Gemini baseline produced 0 scored examples; cannot compare.",
        }
    local_acc = float(local["mean_accuracy"])
    gem_acc = float(gemini["mean_accuracy"])
    acc_gap = round(local_acc - gem_acc, 4)
    speedup = (
        round(float(gemini["latency_p50_ms"]) / max(float(local["latency_p50_ms"]), 1e-6), 1)
        if local["latency_p50_ms"] > 0
        else 9999.0
    )
    within_3pct = acc_gap >= -0.03
    faster_3x = speedup >= 3.0
    cheaper_10x = float(gemini.get("cost_per_1k_usd", 0.0)) > 0.0
    adopt = within_3pct and (faster_3x or cheaper_10x)
    reason = (
        "Meets Gate 9 rule (within 3% accuracy and >=3x faster / >=10x cheaper)."
        if adopt
        else f"Below Gate 9 accuracy rule (delta={acc_gap * 100:+.1f} pts, need >= -3.0 pts)."
    )
    return {
        "adopt_local": adopt,
        "accuracy_delta": acc_gap,
        "speedup_p50_x": speedup,
        "within_3pct": within_3pct,
        "faster_3x": faster_3x,
        "cheaper_10x": cheaper_10x,
        "reason": reason,
    }


def _row_md(name: str, m: dict[str, Any], lat_fmt: str) -> str:
    acc = m["accuracy"]
    return (
        f"| {name} | {acc['route'] * 100:.1f}% | {acc['risk'] * 100:.1f}% | "
        f"{acc['command_vs_chatter'] * 100:.1f}% | {m['mean_accuracy'] * 100:.1f}% | "
        f"{m['exact_match'] * 100:.1f}% | {m['latency_p50_ms']:{lat_fmt}} | "
        f"{m['latency_p95_ms']:{lat_fmt}} | ${m['cost_per_1k_usd']:.4f} |"
    )


def _render_md(report: dict[str, Any]) -> str:
    loc = report["local"]
    gem = report["gemini"]
    dec = report["decision"]
    dataset = report["dataset"]
    n_train = report["train_count"]
    n_test = report["test_count"]
    gem_model = gem.get("model", "n/a")
    gem_cnt = gem.get("count", 0)
    gem_err = gem.get("errors", 0)
    delta_pct = dec.get("accuracy_delta", 0) * 100
    speedup = dec.get("speedup_p50_x", 0)
    lines = [
        "# Phase 9 — Local Decision Model vs Gemini Flash",
        "",
        f"- Dataset: `{dataset}` (train={n_train}, test={n_test})",
        f"- Gemini model: `{gem_model}` (scored={gem_cnt}, errors={gem_err})",
        "",
        "| Model | Route | Risk | Kind | Mean | Exact | p50 ms | p95 ms | Est. $/1k |",
        "| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
        _row_md("Local numpy LR", loc, ".3f"),
    ]
    if gem.get("count"):
        lines.append(_row_md(str(gem["model"]), gem, ".1f"))
    lines.extend(
        [
            "",
            "## Gate 9 Decision",
            "",
            f"- **Adopt local model:** `{dec['adopt_local']}`",
            f"- **Reason:** {dec['reason']}",
            f"- **Accuracy delta (local - Gemini):** `{delta_pct:+.1f} pts`",
            f"- **Latency speedup (p50):** `{speedup:.1f}x`",
        ]
    )
    return "\n".join(lines) + "\n"


def main() -> int:
    load_dotenv()
    parser = argparse.ArgumentParser(description="Run Phase 9 decision model benchmark.")
    parser.add_argument("--max-gemini", type=int, default=60)
    parser.add_argument("--skip-gemini", action="store_true")
    args = parser.parse_args()

    rows = [
        json.loads(line)
        for line in DATASET_PATH.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    train, test = stratified_split(rows, key="route", test_ratio=0.25, seed=42)

    local = _eval_local(train, test)
    cfg = load_config()
    if args.skip_gemini:
        gemini: dict[str, Any] = {"model": cfg.agent.model, "count": 0, "skipped": True}
    else:
        gemini = _eval_gemini(test, model_name=cfg.agent.model, max_calls=args.max_gemini)
        if gemini.get("count") and gemini["count"] < len(test):
            local = _eval_local(train, test[: gemini["count"]])

    report = {
        "dataset": str(DATASET_PATH),
        "train_count": len(train),
        "test_count": len(test),
        "local": local,
        "gemini": gemini,
        "decision": _decide(local, gemini),
    }

    REPORT_JSON.parent.mkdir(parents=True, exist_ok=True)
    REPORT_JSON.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    REPORT_MD.write_text(_render_md(report), encoding="utf-8")
    print(REPORT_MD.read_text(encoding="utf-8"))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
