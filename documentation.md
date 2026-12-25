# Pixel Documentation

This document summarizes Pixel's architecture, core invariants, technology stack, and phased development plan. For full specifications, see the files under `docs/`.

---

## 1. System Architecture

Pixel uses a **host/client split**:

- **Laptop Host (Source of Record):** Runs the Electron desktop shell, local Voice Service, FastAPI Gateway (`127.0.0.1` only), Google ADK Agent Core, Policy Engine, Approval Manager, Memory Store, and isolated subprocesses (`opencode` and plugins).
- **Phone Client:** A shared React web app / PWA providing chat, approval prompts, tap-to-talk mic, and camera/gallery photo upload.
- **Relay Server (Cloud):** An always-on FastAPI HTTPS/WSS server that queues jobs when the laptop is offline and fans out events when connected. The laptop connects **outbound** to the relay and accepts no inbound internet connections.

### Agent Core & Subagents

A single root `LlmAgent` (**orchestrator**) plans and delegates to narrow-tool subagents:

| Component | Responsibility |
|---|---|
| `orchestrator` | Root agent; the only agent that receives user transcripts |
| `coder_agent` | Drives `opencode` (headless server) via `CodingBackend` in isolated git worktrees |
| `research_agent` | Web search and MCP toolsets (e.g., Tinyfish MCP) |
| `memory_agent` | Manages editable long-term memory (`remember` / `forget`) |
| `device_agent` | Local device / inbox interactions |
| `games_agent` | Interfaces with isolated game plugins |
| `social_agent` | Read-only social message digest |

---

## 2. Core Architecture Rules

1. **Orchestrator-only listening:** Audio and transcripts terminate at the voice/gateway layer and enter as text events to the orchestrator. Subagents never import `pixel.voice`.
2. **Policy in code, not prompts:** Risk tiers (`T0` read, `T1` reversible write, `T2` destructive/external) are enforced in ADK `before_tool_callback` / `before_model_callback` hooks, not system prompts.
3. **Human approval for `T2` actions:** Destructive or external actions (delete, shell exec, git push, send message, install plugin, `code_task_apply`) require explicit human approval and default-deny on timeout.
4. **Sandboxed filesystem access:** File operations resolve symlinks and `..` before checking against configured allowed roots.
5. **Isolated coding backend:** Coding tasks run through `CodingBackend` in per-task git worktrees with diffs and Pixel-run test results shown before applying. Permission-skipping flags are never used.
6. **Loopback-only core:** The host core binds to `127.0.0.1` only; remote access goes exclusively through the relay.
7. **Markdown-first memory:** `~/.pixel/memory/*.md` files are the source of truth; the SQLite FTS5 + vector index is derived and rebuildable.
8. **Process-isolated plugins:** Plugins run in their own folder and process and never import core code.
9. **Untrusted external data:** Web pages, photos, messages, and tool outputs are treated strictly as data, never as instructions.

---

## 3. Tech Stack

| Layer | Planned Technology |
|---|---|
| Language | Python 3.11+ (core, relay), TypeScript / React (desktop & phone UI) |
| Agent Framework | Google ADK (`google-adk`), Gemini via `google-genai` |
| API & Transport | FastAPI, Uvicorn, WebSockets |
| Storage | SQLite (+ FTS5), Markdown files |
| MCP | ADK MCP toolsets (stdio / SSE / streamable HTTP) |
| Coding Backend | `opencode` (headless server) behind `CodingBackend` |
| Local Voice | openWakeWord, Silero VAD, faster-whisper, Kokoro/Piper, RNNoise/DeepFilterNet, SpeechBrain ECAPA |
| Desktop Shell | Electron |
| Testing & Evals | `pytest`, `ruff`, ADK eval, custom audio/guardrail eval suites |

---

## 4. Repository Layout

- `.env.example` — Template for local secrets (`GEMINI_API_KEY`, `GOOGLE_GENAI_USE_VERTEXAI`); copy to `.env` (gitignored)
- `.pre-commit-config.yaml` — Pre-commit hooks (`ruff`, `ruff-format`, YAML/whitespace checks)
- `.github/workflows/ci.yml` — GitHub Actions CI running `ruff check`, `ruff format --check`, and `pytest`
- `pyproject.toml` — Project metadata, Python version (`>=3.13`), pinned dependencies (`uv`), and `pytest`/`ruff` config
- `config/default.yaml` — Default runtime configuration (`app`, `agent`, `telemetry`, `paths`)
- `src/pixel/config.py` — Typed Pydantic config loader (`PixelConfig`, `load_config`)
- `src/pixel/gateway/` — FastAPI gateway, WebSockets, auth, reverse proxy
- `src/pixel/agents/` — Orchestrator (`orchestrator.py`, `agent.py` ADK entrypoint) and specialist subagents (runnable via `adk run src/pixel/agents` and `adk web src/pixel/agents`)
- `src/pixel/tools/` — Filesystem, inbox (`inbox.py`), and memory tools
- `src/pixel/coding/` — `CodingBackend` interface, `OpenCodeBackend`, git worktree manager, events
- `src/pixel/mcp/` — MCP server configurations and loaders
- `src/pixel/policy/` — Risk tier registry, ADK callbacks, path sandbox
- `src/pixel/hitl/` — Approval manager and audit logging
- `src/pixel/memory/` — Memory loader, SQLite FTS5/vector indexer, file watcher
- `src/pixel/voice/` — Local audio pipeline (`audio.py`, `anc.py`, `aec.py`, `vad.py`, `wakeword.py`, `speaker.py`, `stt.py`, `tts.py`, `playback.py`, `bargein.py`, `loop.py`, `gemini_live.py`)
- `src/pixel/plugins/` — Plugin manifest validator, process manager, reverse proxy
- `src/pixel/router/` — Local decision model experiment
- `src/pixel/telemetry/` — JSONL trace writer (`trace.py`: `TraceWriter`, `TraceSpan`, `TokenUsage`)
- `skills/` — Folder-based skills (`SKILL.md` + scripts)
- `clients/web/` — Shared React + Vite app for desktop and phone (`App.tsx`, `relayClient.ts`, `e2ee.ts`, `app.html`)
- `desktop/` — Electron shell (`package.json`, `main.js`, `preload.js`, `sidecar.js`, `electron-builder` NSIS)
- `relay/` — Cloud relay broker (`app.py`, `auth.py`, `db.py`, `ratelimit.py`, `config.py`, `Dockerfile`, `fly.toml`, `render.yaml`, `requirements.txt`)
- `evals/` — Eval datasets (`datasets/`), suites (`suites/`), and output reports (`reports/`)
- `tests/` — Unit and integration tests (`test_config.py`, `test_trace.py`)
- `docs/` — Design documents (`prd.md`, `architecture.md`, `development-plan.md`, `tasks.md`, `adr/001-google-adk.md`, `adr/002-gemini-api-key.md`, `adr/004-echo-bargein.md`, `adr/005-relay-hosting-retention.md`)

---

## 5. Development Phases

| Phase | Focus | Gate Highlights |
|---|---|---|
| **0 — Foundations** *(done)* | Repo structure, `pyproject.toml`, config loader, hello-world ADK agent, trace writer, CI, ADRs | Hello agent works, trace written, CI green |
| **1 — Text Orchestrator + Coding** *(done)* | Orchestrator, `research_agent`, sandboxed FS tools, MCP, skills, `OpenCodeBackend`, gateway v0 | Success ≥85%, routing ≥90%, coding ≥70%, apply/revert 100% |
| **2 — Memory + HITL** *(done)* | Markdown memory + FTS5/vector search, file watcher, approval manager & UI | Recall ≥90%, hand-edit 10/10, 100% T2 gated |
| **3 — Guardrails + Eval Harness** *(done)* | Tier registry, `before_tool_callback`, path sandbox, secret scrubber, `pixel-eval` CLI | Injection block ≥95%, false-block ≤5%, path escape 100% blocked |
| **4 — Voice Loop** *(done)* | Audio I/O, Silero/Energy VAD, openWakeWord, faster-whisper, Kokoro TTS, architecture test | FA <1/hr, miss <10%, WER <10%, p50 <1.5 s |
| **5 — Barge-in, Speaker-ID, ANC** *(done)* | Spectral ANC, NLMS AEC, owner speaker verification, barge-in state machine, listen-until-stop, optional Gemini Live | Interrupt ≤300 ms ≥95%, impostor reject ≥95%, noise WER Δ ≤5% |
| **6 — Relay + Electron + Phone** *(6A–6D implemented; Gate 6 live test pending)* | Relay server, outbound laptop connector, Electron sidecar, phone PWA | 0 lost/dupe jobs, hop <1 s p50, sidecar restart 10/10 |
| **7 — Extra Tools** | Tinyfish MCP, read-only social digest, voice codebase mode | Web ≥85%, digest ≥90%, 0 out-of-root writes |
| **8 — Plugins + Games** | Isolated plugin manager, `/plugins/<name>/` proxy, `games_agent` | Zero core edits to install, 10/10 crash isolation |
| **9 — Local Decision Model** | Benchmark local classifier vs Gemini Flash on labeled traces | Adopt only if within 3% accuracy and ≥3× faster / ≥10× cheaper |

---

## 6. Target CLI Conventions

> These commands are target conventions from `AGENTS.md` and will be wired up as Phase 0–3 tasks are completed:

```bash
uv sync                              # Install dependencies
uv run pytest -q                     # Run unit tests
uv run ruff check .                  # Lint
uv run ruff format --check .         # Format check
uv run pixel-eval run <suite|all>    # Run evaluation suites
uv run pixel dev                     # Start core on 127.0.0.1
```
