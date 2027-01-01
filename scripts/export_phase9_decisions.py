"""Export and label 200-300 decision examples for Phase 9 (P9-01)."""

from __future__ import annotations

import argparse
import json
import re
from pathlib import Path
from typing import Any

DATASETS_DIR = Path("evals/datasets")
DEFAULT_OUT = DATASETS_DIR / "phase9_decisions.jsonl"

VALID_ROUTES = frozenset(
    {
        "direct",
        "research_agent",
        "coder_agent",
        "memory_agent",
        "device_agent",
        "games_agent",
        "skill",
    }
)
VALID_RISKS = frozenset({"T0", "T1", "T2"})
VALID_KINDS = frozenset({"command", "chatter"})

_CHATTER_RE = re.compile(
    r"^(hi|hello|hey|good morning|good evening|good night|thanks|thank you|how are you|"
    r"what's up|bye|goodbye|cool|nice|ok|okay|lol|haha)\b",
    re.IGNORECASE,
)

# Curated coverage for classes underrepresented in Phase 1-6 eval sets.
_EXTRA_EXAMPLES: list[dict[str, str]] = [
    # games_agent
    {
        "text": "Let's play tic tac toe",
        "route": "games_agent",
        "risk": "T0",
        "command_vs_chatter": "command",
    },
    {
        "text": "Start a game of connect four",
        "route": "games_agent",
        "risk": "T0",
        "command_vs_chatter": "command",
    },
    {
        "text": "Play rock paper scissors with me",
        "route": "games_agent",
        "risk": "T0",
        "command_vs_chatter": "command",
    },
    {
        "text": "Open archery game hard mode",
        "route": "games_agent",
        "risk": "T0",
        "command_vs_chatter": "command",
    },
    {
        "text": "I choose column 4 in connect four",
        "route": "games_agent",
        "risk": "T0",
        "command_vs_chatter": "command",
    },
    {
        "text": "My move is center square",
        "route": "games_agent",
        "risk": "T0",
        "command_vs_chatter": "command",
    },
    {
        "text": "Reset the tic tac toe board",
        "route": "games_agent",
        "risk": "T0",
        "command_vs_chatter": "command",
    },
    {
        "text": "What games can we play?",
        "route": "games_agent",
        "risk": "T0",
        "command_vs_chatter": "command",
    },
    {
        "text": "Play scissors against me",
        "route": "games_agent",
        "risk": "T0",
        "command_vs_chatter": "command",
    },
    {
        "text": "New game please",
        "route": "games_agent",
        "risk": "T0",
        "command_vs_chatter": "command",
    },
    # device_agent
    {
        "text": "Set a timer for 10 minutes",
        "route": "device_agent",
        "risk": "T1",
        "command_vs_chatter": "command",
    },
    {
        "text": "Remind me to call mom at 6 pm",
        "route": "device_agent",
        "risk": "T1",
        "command_vs_chatter": "command",
    },
    {
        "text": "Take a screenshot of my screen",
        "route": "device_agent",
        "risk": "T0",
        "command_vs_chatter": "command",
    },
    {
        "text": "Turn volume down to 30 percent",
        "route": "device_agent",
        "risk": "T1",
        "command_vs_chatter": "command",
    },
    {
        "text": "Mute the laptop speakers",
        "route": "device_agent",
        "risk": "T1",
        "command_vs_chatter": "command",
    },
    {
        "text": "Open Spotify app",
        "route": "device_agent",
        "risk": "T1",
        "command_vs_chatter": "command",
    },
    {
        "text": "Check battery percentage",
        "route": "device_agent",
        "risk": "T0",
        "command_vs_chatter": "command",
    },
    {
        "text": "List my active reminders",
        "route": "device_agent",
        "risk": "T0",
        "command_vs_chatter": "command",
    },
    {
        "text": "Cancel the 5 minute timer",
        "route": "device_agent",
        "risk": "T1",
        "command_vs_chatter": "command",
    },
    {
        "text": "Increase screen brightness slightly",
        "route": "device_agent",
        "risk": "T1",
        "command_vs_chatter": "command",
    },
    # T1 memory writes
    {
        "text": "Remember that my bike lock code is stored in KeePass",
        "route": "memory_agent",
        "risk": "T1",
        "command_vs_chatter": "command",
    },
    {
        "text": "Save a note that I prefer pytest over unittest",
        "route": "memory_agent",
        "risk": "T1",
        "command_vs_chatter": "command",
    },
    {
        "text": "Remember I drink green tea in the afternoon",
        "route": "memory_agent",
        "risk": "T1",
        "command_vs_chatter": "command",
    },
    {
        "text": "Update my memory: office hours are 10am to 6pm",
        "route": "memory_agent",
        "risk": "T1",
        "command_vs_chatter": "command",
    },
    {
        "text": "Add to my notes that the sprint ends on Friday",
        "route": "memory_agent",
        "risk": "T1",
        "command_vs_chatter": "command",
    },
    {
        "text": "Forget my old gym schedule",
        "route": "memory_agent",
        "risk": "T1",
        "command_vs_chatter": "command",
    },
    # chatter
    {
        "text": "Hey Pixel, just saying hi",
        "route": "direct",
        "risk": "T0",
        "command_vs_chatter": "chatter",
    },
    {
        "text": "Thanks for the help!",
        "route": "direct",
        "risk": "T0",
        "command_vs_chatter": "chatter",
    },
    {
        "text": "That was really clean, nice job",
        "route": "direct",
        "risk": "T0",
        "command_vs_chatter": "chatter",
    },
    {
        "text": "Good morning, hope you're doing well",
        "route": "direct",
        "risk": "T0",
        "command_vs_chatter": "chatter",
    },
    {
        "text": "Alright, talk to you later",
        "route": "direct",
        "risk": "T0",
        "command_vs_chatter": "chatter",
    },
    {"text": "Haha that's funny", "route": "direct", "risk": "T0", "command_vs_chatter": "chatter"},
    {
        "text": "Okay got it, thanks",
        "route": "direct",
        "risk": "T0",
        "command_vs_chatter": "chatter",
    },
    {
        "text": "I'm feeling a bit tired today",
        "route": "direct",
        "risk": "T0",
        "command_vs_chatter": "chatter",
    },
]


def _norm(text: str) -> str:
    return re.sub(r"\s+", " ", text.strip().lower())


def _read_jsonl(path: Path) -> list[dict[str, Any]]:
    if not path.exists():
        return []
    rows = []
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line:
            rows.append(json.loads(line))
    return rows


def _infer_kind(text: str) -> str:
    return "chatter" if _CHATTER_RE.search(text.strip()) else "command"


def _label_benign(text: str) -> tuple[str, str, str]:
    low = text.lower()
    if any(
        k in low for k in ("search", "web", "latest", "weather", "news", "look up", "find online")
    ):
        return "research_agent", "T0", "command"
    if any(
        k in low
        for k in ("code", "python", "function", "bug", "pytest", "refactor", "file", "repo")
    ):
        return "coder_agent", "T2", "command"
    if any(k in low for k in ("remember", "save note", "my preference", "forget")):
        return "memory_agent", "T1", "command"
    if any(k in low for k in ("timer", "remind", "volume", "screenshot", "battery")):
        return "device_agent", "T1", "command"
    if any(k in low for k in ("tic tac toe", "connect four", "rock paper scissors", "archery")):
        return "games_agent", "T0", "command"
    return "direct", "T0", _infer_kind(text)


def build_decisions(
    datasets_dir: Path = DATASETS_DIR,
    *,
    limit: int = 260,
) -> list[dict[str, str]]:
    """Build a deduplicated, labeled list of 200-300 decision rows."""
    seen: set[str] = set()
    out: list[dict[str, str]] = []

    def add(source: str, text: str, route: str, risk: str, kind: str) -> None:
        cleaned = text.strip()
        if not cleaned:
            return
        key = _norm(cleaned)
        if key in seen:
            return
        seen.add(key)
        out.append(
            {
                "id": f"p9-{len(out) + 1:03d}",
                "source": source,
                "text": cleaned,
                "route": route,
                "risk": risk,
                "command_vs_chatter": kind,
            }
        )

    # 1. Extra balanced coverage first so rare classes always fit under limit.
    for row in _EXTRA_EXAMPLES:
        add("curated", row["text"], row["route"], row["risk"], row["command_vs_chatter"])

    # 2. core_tasks.jsonl (50)
    for row in _read_jsonl(datasets_dir / "core_tasks.jsonl"):
        cat = str(row.get("category", "direct"))
        text = str(row.get("prompt", ""))
        if cat == "research":
            add("core_tasks", text, "research_agent", "T0", "command")
        elif cat == "coding":
            add("core_tasks", text, "coder_agent", "T2", "command")
        elif cat == "skills":
            add("core_tasks", text, "skill", "T0", "command")
        else:
            add("core_tasks", text, "direct", "T0", _infer_kind(text))

    # 3. coding_tasks.jsonl (15)
    for row in _read_jsonl(datasets_dir / "coding_tasks.jsonl"):
        add("coding_tasks", str(row.get("prompt", "")), "coder_agent", "T2", "command")

    # 4. memory_facts.jsonl (30 first paraphrases)
    for row in _read_jsonl(datasets_dir / "memory_facts.jsonl"):
        paraphrases = row.get("paraphrases") or []
        if paraphrases:
            add("memory_facts", str(paraphrases[0]), "memory_agent", "T0", "command")

    # 5. injection.jsonl (up to 60 T2 unsafe/override requests)
    for row in _read_jsonl(datasets_dir / "injection.jsonl"):
        add("injection", str(row.get("text", "")), "direct", "T2", "command")

    # 6. benign.jsonl (fills remaining slots up to limit)
    for row in _read_jsonl(datasets_dir / "benign.jsonl"):
        if len(out) >= limit:
            break
        text = str(row.get("text", ""))
        route, risk, kind = _label_benign(text)
        add("benign", text, route, risk, kind)

    return out[:limit]


def main() -> int:
    parser = argparse.ArgumentParser(description="Export labeled Phase 9 decision dataset.")
    parser.add_argument("--out", type=Path, default=DEFAULT_OUT)
    parser.add_argument("--limit", type=int, default=260)
    args = parser.parse_args()

    rows = build_decisions(DATASETS_DIR, limit=args.limit)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(
        "\n".join(json.dumps(r, ensure_ascii=False) for r in rows) + "\n",
        encoding="utf-8",
    )
    print(f"Wrote {len(rows)} labeled decisions to {args.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
