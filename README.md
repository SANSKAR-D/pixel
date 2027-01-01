# Pixel

A voice-first, multi-agent personal assistant that runs on your laptop (host) and your phone (client).

> **Status:** Phases 0–9 complete (**Gate 9** passed); in Phase 10 (Hardening & release).

## Overview

- **Single listening orchestrator:** One Google ADK root agent (`orchestrator`) receives text/transcripts and delegates work to specialist subagents (`coder`, `research`, `memory`, `device`, `games`, `social`).
- **Coding via `opencode`:** Coding tasks run through a `CodingBackend` interface in isolated git worktrees, with diffs and test results shown before applying.
- **Policy in code & HITL:** Risk tiers (`T0` read, `T1` reversible write, `T2` destructive/external) and path sandboxes are enforced in ADK callbacks, with human approval required for `T2` actions.
- **Editable long-term memory:** Human-readable Markdown files (`~/.pixel/memory/*.md`) backed by a rebuildable SQLite FTS5 + vector index.
- **Local voice, cloud reasoning:** Wake word, VAD, speaker verification, ANC/AEC, STT, and TTS run locally; planning and generation use Gemini via `google-genai`.
- **Host/client split:** The laptop core listens on `127.0.0.1` only (Electron shell + Python sidecar) and connects outbound to a relay server for phone access.

## Repository Structure

```text
pixel/
  .env.example             # Environment variable template (copy to .env, never commit .env)
  .pre-commit-config.yaml  # Pre-commit hooks (ruff, whitespace, YAML)
  .github/workflows/ci.yml # GitHub Actions CI (ruff + pytest)
  pyproject.toml           # Project metadata, dev tools (pytest, ruff), & dependencies (Python >=3.13, uv)
  config/
    default.yaml           # Default runtime configuration
    example.yaml           # Annotated configuration template (no secrets)
  src/pixel/
    config.py              # Pydantic config loader (load_config, PixelConfig)
    gateway/               # FastAPI (127.0.0.1), WebSockets, outbound relay_client, relay_handler & e2ee
    agents/                # Orchestrator (orchestrator.py, agent.py) and subagents (research, coder, memory, device)
    tools/                 # Sandboxed filesystem (fs.py), inbox (inbox.py), and memory tools
    coding/                # CodingBackend interface, opencode backend, git worktrees
    mcp/                   # MCP server configs and toolset loader (loader.py)
    policy/                # Risk tiers, guardrail callbacks, path sandbox
    hitl/                  # Human-in-the-loop approval manager
    memory/                # Markdown memory service, indexer, file watcher
    voice/                 # ANC, AEC, VAD, wake word, speaker ID, STT, TTS, barge-in, Gemini Live
    plugins/               # Isolated mini-game / mini-site plugin manager & proxy
    router/                # Local decision model (Phase 9 experiment)
    telemetry/             # Trace writer (trace.py -> JSONL) and observability
  skills/                  # On-demand folder-based skills (SKILL.md)
  clients/web/             # Shared React + Vite app (desktop + phone PWA: chat, jobs, approvals, mic, photo)
  desktop/                 # Electron shell (main.js, preload.js, sidecar.js, tray, hotkeys, electron-builder)
  relay/                   # Relay server (app.py, auth.py, db.py, ratelimit.py, config.py) + Dockerfile, fly.toml, render.yaml
  evals/                   # Eval datasets, suites, and reports
  tests/                   # Automated tests
  docs/                    # PRD, setup guide, architecture, development plan, tasks, ADRs (001-007)
```

## Quick Start

See [docs/setup.md](docs/setup.md) for the full setup guide (core, Electron desktop, phone relay, Playwright MCP, and voice overlay).

```bash
uv sync
cp .env.example .env                    # Add GEMINI_API_KEY (never commit .env)
npm --prefix clients/web install && npm --prefix clients/web run build
npm --prefix desktop install && npm --prefix desktop start
```

## Common Commands

```bash
npm --prefix desktop start              # Launch Electron desktop app + Python sidecar
npm --prefix desktop run overlay        # Launch standalone voice overlay
npm --prefix desktop test               # Electron unit tests
npm --prefix clients/web run build      # Typecheck + build shared React UI
uv run --offline --no-sync pytest -q    # Python unit tests
uv run --offline --no-sync ruff check . # Lint
```

## Voice & Eval Commands (Phase 4–5)

```bash
uv run --offline --no-sync python -m pixel.voice.speaker --duration 25   # Enroll owner voiceprint
uv run --offline --no-sync python -m pixel.voice.speaker --verify        # Verify owner vs impostor
uv run --offline --no-sync python -m evals.suites.voice_bargein         # Gate 5 barge-in/reject/soak eval
uv run --offline --no-sync python -m evals.suites.voice_noise_wer       # Gate 5 WER in noise vs quiet
```

## Documentation

- [docs/setup.md](docs/setup.md) — Step-by-step setup guide (desktop, phone relay, voice overlay, Playwright MCP)
- [docs/PRODUCT.md](docs/PRODUCT.md) — Product & design tokens
- [documentation.md](documentation.md) — Architecture, design rules, stack, and phase roadmap
- [docs/prd.md](docs/prd.md) — Product Requirements Document
- [docs/architecture.md](docs/architecture.md) — System architecture and component design
- [docs/development-plan.md](docs/development-plan.md) — Development plan
- [docs/tasks.md](docs/tasks.md) — Phased task checklist
- [agent-phases.md](agent-phases.md) — Phase briefs and gate criteria

## License

[MIT](LICENSE)
