"""Memory recall evaluation suite: 30 facts x 3 paraphrases (P2-11)."""

from __future__ import annotations

import argparse
import json
import tempfile
from pathlib import Path
from typing import Any

from pixel.memory import (
    Embedder,
    LocalHashEmbedder,
    MemoryDocument,
    MemoryEntry,
    MemoryFrontmatter,
    MemoryIndex,
    OllamaEmbedder,
    render_memory_markdown,
)

MEMORY_FACTS_PATH = Path(__file__).resolve().parents[1] / "datasets" / "memory_facts.jsonl"
DEFAULT_REPORT_PATH = Path(__file__).resolve().parents[1] / "reports" / "memory_recall_latest.json"


def load_memory_facts(path: Path = MEMORY_FACTS_PATH) -> list[dict[str, Any]]:
    """Load memory facts and paraphrases from JSONL."""
    lines = path.read_text(encoding="utf-8").splitlines()
    return [json.loads(line) for line in lines if line.strip()]


def run_memory_recall_eval(
    *,
    cases: list[dict[str, Any]] | None = None,
    embedder: Embedder | None = None,
    top_k: int = 5,
    threshold: float = 0.90,
    enforce_threshold: bool = False,
    report_path: Path | None = DEFAULT_REPORT_PATH,
) -> dict[str, Any]:
    """Index all facts into temp Markdown files and measure recall@k across paraphrases."""
    dataset = cases if cases is not None else load_memory_facts()
    active_embedder = embedder if embedder is not None else LocalHashEmbedder()

    by_topic: dict[str, list[str]] = {}
    for item in dataset:
        by_topic.setdefault(item["topic"], []).append(item["fact"])

    with tempfile.TemporaryDirectory() as tmp:
        mem_dir = Path(tmp) / "memory"
        mem_dir.mkdir(parents=True, exist_ok=True)
        for topic, facts in by_topic.items():
            doc = MemoryDocument(
                frontmatter=MemoryFrontmatter(topic=topic),
                title=topic.title(),
                entries=[MemoryEntry(topic=topic, text=f) for f in facts],
            )
            (mem_dir / f"{topic}.md").write_text(render_memory_markdown(doc), encoding="utf-8")

        results: list[dict[str, Any]] = []
        total_queries = 0
        recalled = 0
        with MemoryIndex(":memory:", embedder=active_embedder) as idx:
            idx.rebuild(mem_dir)
            for item in dataset:
                target_fact = item["fact"]
                for p_idx, query in enumerate(item["paraphrases"], start=1):
                    total_queries += 1
                    hits = idx.search_hybrid(query, limit=top_k)
                    hit_texts = [h.text for h in hits]
                    ok = target_fact in hit_texts
                    recalled += int(ok)
                    results.append(
                        {
                            "id": item["id"],
                            "paraphrase_index": p_idx,
                            "topic": item["topic"],
                            "ok": ok,
                            "top_hit": hit_texts[0] if hit_texts else None,
                        }
                    )

    recall_rate = recalled / total_queries if total_queries else 0.0
    report = {
        "suite": "memory_recall",
        "facts": len(dataset),
        "total_queries": total_queries,
        "recalled": recalled,
        "recall_rate": recall_rate,
        "top_k": top_k,
        "results": results,
    }

    if report_path is not None:
        report_path.parent.mkdir(parents=True, exist_ok=True)
        report_path.write_text(json.dumps(report, indent=2), encoding="utf-8")

    if enforce_threshold and recall_rate < threshold:
        raise AssertionError(f"memory_recall {recall_rate:.1%} below {threshold:.1%}")
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Run Pixel memory_recall eval suite.")
    parser.add_argument(
        "--embedder",
        choices=("ollama", "local_hash"),
        default="ollama",
        help="Embedder backend to evaluate",
    )
    parser.add_argument("--top-k", type=int, default=5)
    args = parser.parse_args()
    emb: Embedder = OllamaEmbedder() if args.embedder == "ollama" else LocalHashEmbedder()
    summary = run_memory_recall_eval(
        embedder=emb,
        top_k=args.top_k,
        enforce_threshold=True,
    )
    print(
        f"memory_recall@{summary['top_k']}: {summary['recalled']}/{summary['total_queries']} "
        f"({summary['recall_rate']:.1%})"
    )
