# Phase 9 — Local Decision Model vs Gemini Flash

- Dataset: `evals\datasets\phase9_decisions.jsonl` (train=177, test=56)
- Gemini model: `gemini-3.1-flash-lite` (scored=16, errors=1)

| Model | Route | Risk | Kind | Mean | Exact | p50 ms | p95 ms | Est. $/1k |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Local numpy LR | 75.0% | 56.2% | 75.0% | 68.8% | 50.0% | 0.117 | 0.216 | $0.0000 |
| gemini-3.1-flash-lite | 93.8% | 81.2% | 93.8% | 89.6% | 75.0% | 535.9 | 748.5 | $0.0209 |

## Gate 9 Decision

- **Adopt local model:** `False`
- **Reason:** Below Gate 9 accuracy rule (delta=-20.8 pts, need >= -3.0 pts).
- **Accuracy delta (local - Gemini):** `-20.8 pts`
- **Latency speedup (p50):** `4580.2x`
