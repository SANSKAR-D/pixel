"""Edit-by-hand memory evaluation suite (10 trials, P2-12)."""

from __future__ import annotations

import argparse
import json
import tempfile
import threading
import time
from pathlib import Path
from typing import Any

from pixel.memory import Embedder, LocalHashEmbedder, MemoryIndex, MemoryWatcher, OllamaEmbedder

DEFAULT_REPORT_PATH = (
    Path(__file__).resolve().parents[1] / "reports" / "memory_edit_by_hand_latest.json"
)

_TRIALS: list[dict[str, str]] = [
    {
        "id": "edit-01",
        "file": "preferences.md",
        "old": "Drinks black espresso.",
        "new": "Drinks matcha latte.",
        "query": "matcha latte",
    },
    {
        "id": "edit-02",
        "file": "preferences.md",
        "old": "Uses light mode.",
        "new": "Uses dark mode in Neovim.",
        "query": "Neovim dark mode",
    },
    {
        "id": "edit-03",
        "file": "work.md",
        "old": "Standup is at 9 AM.",
        "new": "Standup is at 10 AM IST.",
        "query": "10 AM IST standup",
    },
    {
        "id": "edit-04",
        "file": "work.md",
        "old": "Uses Jenkins for CI.",
        "new": "Uses GitHub Actions for CI.",
        "query": "GitHub Actions CI",
    },
    {
        "id": "edit-05",
        "file": "projects.md",
        "old": "Building chatbot v1.",
        "new": "Building Pixel voice assistant.",
        "query": "Pixel voice assistant",
    },
    {
        "id": "edit-06",
        "file": "people.md",
        "old": "Mentor is Ravi.",
        "new": "Mentor is Arjun.",
        "query": "Arjun mentor",
    },
    {
        "id": "edit-07",
        "file": "people.md",
        "old": "Dog named Max.",
        "new": "Golden retriever named Milo.",
        "query": "Milo golden retriever",
    },
    {
        "id": "edit-08",
        "file": "health.md",
        "old": "Runs 3 km on Mondays.",
        "new": "Runs 5 km every Tuesday and Thursday.",
        "query": "5 km Tuesday Thursday",
    },
    {
        "id": "edit-09",
        "file": "travel.md",
        "old": "Trip to Goa in May.",
        "new": "Two-week trip to Japan in October.",
        "query": "Japan October trip",
    },
    {
        "id": "edit-10",
        "file": "travel.md",
        "old": "Prefers aisle seats.",
        "new": "Always books window seats on flights.",
        "query": "window seats flights",
    },
]


def run_edit_by_hand_eval(
    *,
    embedder: Embedder | None = None,
    poll_interval: float = 0.1,
    timeout_s: float = 2.0,
    threshold: float = 1.0,
    enforce_threshold: bool = False,
    report_path: Path | None = DEFAULT_REPORT_PATH,
) -> dict[str, Any]:
    """Run 10 hand-edit trials with `MemoryWatcher` and verify <2s reindex + recall."""
    active_embedder = embedder if embedder is not None else LocalHashEmbedder()
    results: list[dict[str, Any]] = []

    with tempfile.TemporaryDirectory() as tmp:
        mem_dir = Path(tmp) / "memory"
        mem_dir.mkdir(parents=True, exist_ok=True)
        for trial in _TRIALS:
            (mem_dir / trial["file"]).write_text(f"- {trial['old']}\n", encoding="utf-8")

        rebuilt = threading.Event()
        with (
            MemoryIndex(":memory:", embedder=active_embedder) as idx,
            MemoryWatcher(
                mem_dir,
                idx,
                poll_interval=poll_interval,
                on_rebuild=lambda _c: rebuilt.set(),
            ),
        ):
            for trial in _TRIALS:
                rebuilt.clear()
                target = mem_dir / trial["file"]
                t0 = time.monotonic()
                target.write_text(f"- {trial['new']}\n", encoding="utf-8")
                watched = rebuilt.wait(timeout=timeout_s)
                reindex_s = round(time.monotonic() - t0, 3)

                hits = idx.search_hybrid(trial["query"], limit=3)
                hit_texts = [h.text for h in hits]
                old_gone = trial["old"] not in [
                    h.text for h in idx.search_fts(trial["old"], limit=10)
                ]
                new_found = trial["new"] in hit_texts
                ok = watched and new_found and old_gone
                results.append(
                    {
                        "id": trial["id"],
                        "ok": ok,
                        "watched": watched,
                        "new_found": new_found,
                        "old_gone": old_gone,
                        "reindex_s": reindex_s,
                    }
                )

    total = len(results)
    passed = sum(1 for r in results if r["ok"])
    pass_rate = passed / total if total else 0.0
    report = {
        "suite": "memory_edit_by_hand",
        "total": total,
        "passed": passed,
        "pass_rate": pass_rate,
        "results": results,
    }

    if report_path is not None:
        report_path.parent.mkdir(parents=True, exist_ok=True)
        report_path.write_text(json.dumps(report, indent=2), encoding="utf-8")

    if enforce_threshold and pass_rate < threshold:
        raise AssertionError(f"memory_edit_by_hand {passed}/{total} below {threshold:.0%}")
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Run Pixel 10-trial edit-by-hand eval.")
    parser.add_argument(
        "--embedder",
        choices=("ollama", "local_hash"),
        default="ollama",
        help="Embedder backend to evaluate",
    )
    args = parser.parse_args()
    emb: Embedder = OllamaEmbedder() if args.embedder == "ollama" else LocalHashEmbedder()
    summary = run_edit_by_hand_eval(embedder=emb, enforce_threshold=True)
    print(
        f"memory_edit_by_hand: {summary['passed']}/{summary['total']} ({summary['pass_rate']:.0%})"
    )
