# ADR-007: Local Decision Model vs Gemini Flash (Phase 9)

- **Status:** Accepted — **Drop** local model for production routing
- **Date:** 2027-01-01
- **Task:** P9-05 / Gate 9

## Context

Phase 9 evaluates whether a small, zero-cost local classifier can replace Gemini Flash for three routing decisions: `route`, `risk` (`T0`/`T1`/`T2`), and `command_vs_chatter`.

Gate 9 rule:
> Adopt only if accuracy is **within 3%** of Gemini Flash **and** latency is **≥3× faster** (or **≥10× cheaper**). Otherwise document and drop.

## Method

- **Dataset (`P9-01`):** `evals/datasets/phase9_decisions.jsonl` (233 deduplicated labeled decisions built by `scripts/export_phase9_decisions.py`; stratified 75/25 split: `train=177`, `test=56`).
- **Local baseline (`P9-02`):** Pure-`numpy` hashed word (1–2 gram) + char (3–4 gram) vectorizer + L2-regularized multinomial logistic regression (`src/pixel/router/local_classifier.py`).
- **LLM baseline (`P9-03`):** `gemini-3.1-flash-lite` structured JSON prompt on the exact same held-out test split (`scripts/eval_phase9.py`). The run stopped early at `16/56` due to free-tier `429` quota, so both models were scored on the exact same 16 held-out items.

## Results (`evals/reports/phase9_decision_latest.{json,md}`)

| Model | Route | Risk | Kind | Mean | Exact | p50 ms | p95 ms | Est. $/1k |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Local numpy LR | 75.0% | 56.2% | 75.0% | 68.8% | 50.0% | 0.117 | 0.216 | $0.0000 |
| gemini-3.1-flash-lite | 93.8% | 81.2% | 93.8% | 89.6% | 75.0% | 535.9 | 748.5 | $0.0209 |

- **Accuracy delta (local − Gemini):** `-20.8 pts` (fails `≥ -3.0 pts` rule)
- **Latency speedup (p50):** `4580.2×` (passes `≥ 3×` rule)
- **Cost:** `$0.0000` vs `$0.0209` per 1,000 decisions (passes `≥ 10×` cheaper rule)

## Decision

**Do not adopt** the local decision model in the orchestrator hot path. Continue using `gemini-3.1-flash-lite` for routing and risk classification while keeping deterministic Python policy callbacks (`pixel.policy`) as the actual safety enforcement layer.

## Follow-up

If we revisit local routing later, collect 1,000+ real labeled production traces and test a pretrained embedding model (e.g. `nomic-embed-text` via local Ollama) and re-run `scripts/eval_phase9.py` on the full 56+ item held-out split without free-tier rate limits.
