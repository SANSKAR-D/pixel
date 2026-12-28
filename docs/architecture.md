# Pixel — Architecture

> API names below follow Google ADK (Python). ADK moves quickly — verify class/parameter names against the current ADK docs when implementing each phase, and pin versions.

## 1. Architecture at a glance

```mermaid
flowchart TB
  subgraph Phone["Phone client (web app / PWA)"]
    PUI[Chat + approvals UI]
    PMIC[Tap-to-talk mic]
    PCAM[Camera / gallery upload]
  end

  subgraph Relay["Pixel Relay Server (cloud, always on)"]
    RELAY[HTTPS + WSS API\nauth, job queue, presence,\nevent fan-out, temp photo store]
  end

  subgraph Host["Pixel Host (laptop, Electron app)"]
    RC[Relay client\noutbound WSS]
    GW[FastAPI Gateway\nWebSocket + REST]
    subgraph Voice["Voice Service (local)"]
      ANC[ANC + AEC] --> VAD[VAD] --> WW[Wake word] --> SPK[Speaker verify] --> STT[STT]
      TTS[TTS + playback controller]
    end
    subgraph Core["Agent Core (Google ADK)"]
      ORCH[Orchestrator\nroot LlmAgent]
      CODER[coder_agent]
      RES[research_agent]
      MEM[memory_agent]
      DEV[device_agent]
      GAME[games_agent]
      SOC[social_agent]
      ORCH --> CODER & RES & MEM & DEV & GAME & SOC
    end
    POL[Policy engine\nguardrail callbacks]
    HITL[Approval manager]
    MS[(Memory store\nmarkdown + SQLite + vectors)]
    SS[(Session store\nSQLite)]
    PM[Plugin manager]
    ROUTER[Local decision model\n(P2 experiment)]
    EVAL[Eval + trace harness]
  end

  subgraph Ext["External"]
    GEM[Gemini API]
    MCP1[Playwright MCP]
    MCP2[Other MCP servers]
    CLI[opencode\nheadless server]
    PLUG[Plugins\n(games / mini sites)]
  end

  PUI <--> RELAY
  PMIC --> RELAY
  PCAM --> RELAY
  RELAY <-->|laptop connects outbound| RC
  RC <--> GW
  GW <--> Voice
  GW <--> ORCH
  ORCH <--> GEM
  ORCH -.policy hooks.-> POL
  POL <--> HITL
  HITL <--> GW
  ORCH <--> MS
  ORCH <--> SS
  RES --> MCP1
  RES --> MCP2
  CODER --> CLI
  GAME --> PM
  PM --> PLUG
  ROUTER -.optional pre-routing.-> ORCH
  EVAL -.observes.-> Core
```

## 2. Design principles

1. **Orchestrator-only listening.** Audio and transcripts terminate at the gateway/voice service and enter the system as text events to the orchestrator. Subagents never import audio code.
2. **Policy in code, not prompts.** Risk tiers and path sandboxes are enforced by ADK callbacks before tools run.
3. **Local for privacy/latency, cloud for reasoning.** Wake, VAD, speaker-ID, STT, ANC, embeddings, router run locally; planning/generation runs on Gemini.
4. **Host/client split.** Laptop is the host of record; phone is a thin client.
5. **Isolation by process.** Plugins and the coding CLI run as subprocesses; crashes can't take down the core.
6. **Everything measurable.** Every turn emits a trace; every feature has an eval.

## 3. Components

### 3.1 Gateway (FastAPI)
- `WS /ws/session` — bidirectional events (text, audio chunks for phone, approvals, status).
- `POST /upload/photo` — phone photo ingestion.
- `GET/PUT /memory/*` — memory UI/API.
- `GET /plugins`, `POST /plugins/install` — plugin management; reverse proxy `/plugins/<name>/*`.
- Auth: shared secret/token + device pairing; reachable via LAN or Tailscale.

Event envelope (JSON):
```json
{ "id": "uuid", "type": "user_text|user_audio|agent_text|approval_request|approval_response|status|photo_received",
  "session_id": "…", "device": "laptop|phone", "ts": 1734000000, "payload": {} }
```

### 3.2 Agent Core (ADK)

| Agent | Role | Tools | Risk |
|---|---|---|---|
| `orchestrator` (root `LlmAgent`) | Understand intent, plan, delegate, summarize; has **no** dangerous tools | `AgentTool(...)` wrappers for subagents, `memory_read` | T0 |
| `coder_agent` | Delegate coding work to **opencode** through the `CodingBackend` interface; small direct reads/edits itself | `code_task_start/status/send/diff/apply/revert/cancel`, `fs_read`, `fs_search`, `fs_patch` | T1–T2 (`apply` = T2) |
| `research_agent` | Web research | Playwright MCP, search tool | T0 |
| `memory_agent` | Curate memory (add/edit/forget/summarize) | `mem_add`, `mem_edit`, `mem_delete`, `mem_search` | T1 |
| `device_agent` | Photos inbox, files, OS actions | `inbox_list`, `inbox_describe`, `open_app` | T1–T2 |
| `games_agent` | Play games / run plugin games | `game_step`, plugin tools | T0–T1 |
| `social_agent` | Read-only pending message digest | `social_fetch_pending` | T0 |

**Delegation choice:** use `AgentTool` (subagent as a tool) so the orchestrator keeps control of the turn and can call several subagents in parallel; use ADK `sub_agents`/transfer only where a conversational hand-off is desired (e.g., long coding dialogue). Record in ADR-003.

**Runner/session:** `Runner` + persistent session service (SQLite via ADK's database session service) so sessions survive restarts and are shared across devices.

**Skills:** `skills/<name>/SKILL.md` + optional scripts. A `skill_loader` tool lists skills (name + description only) and loads a skill's full instructions on demand to keep context small.

### 3.3 Policy engine (guardrails)
Implemented via ADK callbacks:
- `before_model_callback` — input checks (prompt injection patterns, PII redaction rules).
- `before_tool_callback` — **authoritative gate**: tool allowlist per agent, path sandbox, risk tier lookup, → approval request for T2.
- `after_model_callback` / `after_tool_callback` — output filtering, secret scrubbing, trace logging.

| Tier | Examples | Behavior |
|---|---|---|
| T0 | read file, web search | auto-allow |
| T1 | write inside project root, memory edit | auto-allow + log (undo available) |
| T2 | delete, git push, shell exec, send message, install plugin | **requires approval**, default-deny on timeout |

### 3.4 HITL / Approval manager
- Tool wrapper raises an approval request (use ADK's tool-confirmation / long-running-tool pattern) containing: action, args summary, diff/preview, risk tier.
- Delivered to all connected devices; first response wins; text reply (`yes`, `no`, `edit: …`); voice answers are transcribed to the same text path.
- Timeout (default 60 s) = deny. All decisions logged.

### 3.5 Memory
Three layers:
1. **Working memory** — ADK session state/events.
2. **Long-term memory** — `~/.pixel/memory/*.md` (frontmatter + bullet facts, topic-split). **Source of truth is the files**; user may edit them in any editor.
3. **Index** — SQLite (FTS5) + small local embedding model; rebuilt on file change (file watcher). Exposed to ADK through a custom memory service (`BaseMemoryService` implementation) and `mem_*` tools.

Rules: writes are diff-logged; deletion is soft-delete with 30-day trash; sensitive categories need confirmation before saving.

### 3.6 Voice Service (local)
Cascaded pipeline (chosen for control and privacy; builds on your existing wake-word work):

```
Mic → ANC/AEC → VAD → Wake word → Speaker verify → STT → [text → Orchestrator]
[Orchestrator text] → TTS → playback controller (duck / stop on barge-in)
```

| Stage | Candidate | Notes |
|---|---|---|
| ANC | RNNoise / DeepFilterNet | CPU-friendly |
| AEC | WebRTC AEC / SpeexDSP | **Required** so Pixel doesn't hear itself |
| VAD | Silero VAD | also drives end-of-utterance |
| Wake word | openWakeWord (custom-trained phrase) | |
| Speaker verification | ECAPA-TDNN embedding (SpeechBrain) or Resemblyzer | enroll 20–30 s of your voice; cosine threshold tuned on your data |
| STT | faster-whisper (small/distil, int8) | ~1 GB VRAM |
| TTS | Kokoro / Piper | CPU OK; streaming sentence-by-sentence |

**Barge-in logic:** while TTS plays, VAD + speaker-verify run on the AEC-cleaned mic; if owner speech detected for >150 ms → stop TTS, flush playback queue, enter **continuous listen** until VAD end-of-speech with extended hangover (≈1.2 s) or a "done"/"go" keyword.

**Alternative (experiment, not default):** ADK bidirectional streaming with the Gemini Live API gives native interruption but sends audio to the cloud and doesn't do speaker-specific gating. Keep behind a feature flag after Phase 5 for comparison.

### 3.7 Phone → Relay → Laptop

The phone never talks to the laptop directly. Both connect to **your relay server**; the laptop opens an **outbound** WebSocket, so no ports are opened on your home network and TLS comes from the relay's domain (phone mic/camera work).

```
Phone ──HTTPS/WSS──► Relay ◄──outbound WSS── Laptop (Pixel host)
```

**Job flow**
1. Phone sends `POST /jobs` (or WS message) `{job_id, text|audio_ref|photo_ref, device_id}`.
2. Relay stores it (`queued`), checks laptop presence.
3. **Laptop online:** relay pushes the job over the laptop's WebSocket → `delivered` → core runs the orchestrator → `running` → streams events (text chunks, status, approval requests) back via relay → phone → `done` / `failed`.
4. **Laptop offline:** job stays `queued` (TTL, default 24 h); phone shows "laptop offline — queued". On reconnect the laptop pulls queued jobs in order. Expired jobs → `expired` (phone notified).
5. **Approvals** (HITL) travel the same path; default-deny on timeout, and an approval can only be answered by a paired device.

**Rules**
- Idempotent jobs: every message carries a UUID; the laptop de-duplicates, and reconnect resumes from `last_event_id`.
- Presence via heartbeat (every 5 s; offline after 15 s).
- Photos: phone uploads to relay temp storage → laptop downloads → relay deletes after ack (or TTL).
- Relay is a **broker, not a brain**: no agents run there. Optional later: "cloud-lite" mode (Gemini chat only) when the laptop is offline.
- Optional hardening: end-to-end encrypt payloads with a key exchanged at pairing so the relay only stores ciphertext.
- Phone voice v1 = tap-to-talk (audio sent as a job attachment, transcribed on the laptop). Always-on wake word stays on the laptop.

**Relay API (sketch)**
```
POST /pair/start, /pair/confirm         # one-time code pairing, device keys
POST /jobs   GET /jobs/{id}             # create / status
WS   /ws/phone   WS /ws/host            # event streams
POST /upload (photo/audio)  GET /blob/{id}
GET  /presence
```
Stack: FastAPI + SQLite/Postgres, deployed on a small always-on host behind TLS (Fly.io / Render / Railway / small VPS — check current free tiers).

### 3.8 Plugin system (mini games / mini sites)
```
~/.pixel/plugins/<name>/
  plugin.yaml      # name, type: game|site, entry cmd, port, permissions, voice triggers
  app/…            # independent code (any stack)
  INSTRUCTIONS.md  # how Pixel should use/operate it
```
- Plugin manager: install (copy + validate manifest), start/stop as subprocess on a free port, health-check, restart on crash, **reverse proxy** under `/plugins/<name>/` so it appears inside the Pixel app.
- Plugins cannot import core code; they talk to Pixel only via a small HTTP/WS plugin API (`/api/plugin/…`) with scoped permissions.
- "Author a plugin" skill writes only inside the plugin folder; install is a T2 action.

### 3.9 Local decision model (P2)
Small classifier (sentence embeddings + logistic regression/MLP, optional tiny fine-tuned model) for: (a) agent routing, (b) risk tier, (c) command-vs-chatter detection. Runs as a pre-router: high-confidence → shortcut; low-confidence → LLM. Evaluated head-to-head vs Gemini Flash on a labeled set.

### 3.10 Observability & evals
- Tracing: OpenTelemetry-style spans per stage; stored in SQLite + JSONL.
- Eval harness: `pixel-eval run <suite>`; suites = `core_tasks`, `memory_recall`, `guardrails`, `voice_wake`, `voice_bargein`, `routing`, `sync`. ADK's eval tooling for agent trajectories, plus custom scripts for audio.
- CI gate: block merge if any suite regresses >2% vs last green.

### 3.11 Desktop shell (Electron) and phone access

- **Electron main process** spawns the Python core as a **sidecar** (FastAPI/uvicorn on `127.0.0.1`), monitors health, restarts on crash, and shuts it down on quit.
- **Renderer** is the same React app the phone uses; it talks to the core over the same WebSocket/REST API (no Electron-only logic in the UI).
- **Native extras in Electron:** system tray, autostart, global push-to-talk hotkey, native notifications for approval requests, "show/hide window".
- **Phone access** is via the relay (see 3.7). The core now listens **only on `127.0.0.1`**, so nothing on the laptop is exposed to your network. The Electron main process also runs the relay client alongside the core.
- Laptop asleep or app closed → relay reports "host offline" and queues jobs.

### 3.12 Coding backend (opencode)

**Decision:** use **opencode** as the coding harness instead of building our own. Pixel owns everything *around* it: voice, routing, approvals, memory, sandbox roots and evals. A thin interface keeps the backend swappable.

```python
class CodingBackend(Protocol):
    async def start_task(self, repo: Path, prompt: str, *, model: str | None = None, agent: str = "build") -> TaskHandle: ...
    def events(self, task_id: str) -> AsyncIterator[CodingEvent]: ...   # text, tool_use, file_changed, permission_request, done, error
    async def send(self, task_id: str, message: str) -> None: ...        # follow-up / answer
    async def diff(self, task_id: str) -> Diff: ...
    async def apply(self, task_id: str) -> None: ...                     # merge worktree -> project (T2, needs approval)
    async def revert(self, task_id: str) -> None: ...
    async def cancel(self, task_id: str) -> None: ...
```

**How Pixel talks to opencode (verify flags against the current opencode docs when implementing)**

| Mode | Use | Notes |
|---|---|---|
| `opencode serve` (headless HTTP server, basic auth via `OPENCODE_SERVER_PASSWORD`) | **Primary.** Core starts it on loopback, creates sessions and streams events over HTTP | Avoids MCP cold-start on every run; best for streaming + follow-ups |
| `opencode run --attach <url> "<prompt>"` | Simple fallback, attaches to the running server | One-shot tasks |
| `opencode run --format json "<prompt>"` | Newline-delimited JSON events | **Spike first:** a reported bug lost events in non-interactive JSON mode, so do not depend on it until tested |
| `opencode acp` | Agent Client Protocol over stdin/stdout (nd-JSON) | Possible future alternative |

Useful flags: `--dir` (work directory), `--model provider/model`, `--agent`, `--session` / `--continue`, `--file`. Configure the model/provider (e.g. Gemini) through opencode's provider setup. opencode also reads `AGENTS.md` for project instructions and can use MCP servers (`opencode mcp`); keep MCP servers for the *coder* in opencode's config, separate from Pixel's research MCP tools.

**Task flow**
1. Orchestrator → `coder_agent` → `code_task_start(repo, prompt)`.
2. `workspace.py` creates a **git worktree + branch** `pixel/<task_id>` inside allowed roots (original checkout untouched).
3. Backend runs opencode with `--dir <worktree>`; events stream to the UI and to a **short spoken status** ("editing 3 files, running tests").
4. opencode permission requests → mapped to Pixel HITL (or denied by a restrictive opencode permission config if the API doesn't expose them).
5. On `done`: Pixel collects `git diff`, runs the project's test/lint command itself (independent verification), shows diff + results.
6. User approves → `apply` (merge/cherry-pick to the working branch). Otherwise `revert` deletes the worktree. Both are logged.

**Why this shape:** worktree isolation + diff-before-apply + Pixel-run tests means a bad run can't damage the repo, and the benchmark (task pass rate, cost, time) measures the harness independently of which backend is plugged in.

**Optional later (stretch S1):** a native ADK coding harness behind the same interface, compared head-to-head on the same task suite. Adopt only if it matches opencode within ~10 points pass@1 or is clearly cheaper.

## 4. Data & storage layout

```
~/.pixel/
  config.yaml            # models, thresholds, roots, MCP servers
  memory/*.md            # long-term memory (editable)
  memory/.trash/
  index.sqlite           # FTS + vectors
  sessions.sqlite        # ADK sessions
  inbox/photos/
  speaker/owner.npy      # speaker embedding (local only)
  plugins/
  logs/traces.jsonl
skills/                  # in repo or ~/.pixel/skills
```

## 5. Repository structure

```
pixel/
  pyproject.toml
  config/default.yaml
  src/pixel/
    gateway/        # FastAPI, ws, auth, proxy
    agents/         # orchestrator.py, coder.py, research.py, ...
    tools/          # fs.py, inbox.py, mem.py
    coding/         # backend.py (interface), opencode_backend.py, workspace.py (git worktrees), events.py
    mcp/            # server configs + toolset loaders
    policy/         # tiers.py, callbacks.py, sandbox.py
    hitl/           # approval manager
    memory/         # service.py, indexer.py, watcher.py
    voice/          # anc.py, vad.py, wakeword.py, speaker.py, stt.py, tts.py, barge.py
    plugins/        # manager.py, proxy.py
    router/         # local decision model
    telemetry/
  skills/
  clients/web/         # shared React app (desktop + phone)
  desktop/             # Electron shell (main process, tray, hotkeys)
  relay/               # relay server (FastAPI) + deploy config
  evals/
    datasets/ suites/ reports/
  tests/
  docs/ (prd.md, architecture.md, development-plan.md, tasks.md, adr/)
```

## 6. Tech stack

| Layer | Choice |
|---|---|
| Language | Python 3.11+ (host), TypeScript/React (phone PWA) |
| Agent framework | Google ADK, Gemini (Flash default) via `google-genai` |
| API | FastAPI + uvicorn, WebSockets |
| Storage | SQLite (+ FTS5), markdown files |
| MCP | ADK MCP toolset (stdio / SSE / streamable HTTP) |
| Coding backend | **opencode** (headless server) behind a `CodingBackend` interface |
| Voice | openWakeWord, Silero VAD, faster-whisper, Kokoro/Piper, RNNoise/DeepFilterNet, SpeechBrain ECAPA |
| Networking | Relay server (HTTPS/WSS), outbound WebSocket from laptop |
| Testing | pytest, ADK eval, custom audio eval scripts |
| Packaging | uv/pip, optional Docker for plugins later |

## 7. Resource budget (RTX 4050 6 GB / 16 GB RAM)

| Model | Where | Approx. |
|---|---|---|
| faster-whisper small int8 | GPU | ~1 GB VRAM |
| Embeddings (bge-small-class) | CPU/GPU | <0.5 GB |
| Speaker ECAPA | CPU | small |
| openWakeWord + Silero VAD | CPU | negligible |
| TTS (Kokoro/Piper) | CPU | ~0.3–1 GB RAM |
| Router classifier | CPU | negligible |
| Reasoning LLM | **Gemini API** | 0 local |

Leaves headroom for the IDE and the CLI coding agent. Measure real numbers in Phase 4.

## 8. Security model

- Secrets in env/OS keyring; never in memory files or prompts.
- Allowed roots config for filesystem tools; symlink/`..` resolution before check.
- opencode runs on `127.0.0.1` with a password (`OPENCODE_SERVER_PASSWORD`), works only inside a per-task git worktree under allowed roots, and is never started with permission-skipping flags. Its output is treated as untrusted until the diff is approved.
- Network: local gateway binds to 127.0.0.1 only; internet access only through the relay with token auth.
- Untrusted content (web pages, photos, messages) is marked as data; tool calls triggered right after untrusted content require tier re-check.
- Audio never stored by default; speaker embedding stored locally.
- Relay: device pairing with revocable per-device keys, short-lived JWTs, rate limits, TLS only, jobs/photos auto-deleted after ack or TTL, no agent execution on the relay, minimal logging (no payload content). Laptop never accepts inbound connections from the internet.

## 9. Architecture Decision Records (initial)

| ADR | Decision | Rationale | Revisit when |
|---|---|---|---|
| 001 | Google ADK as agent framework | Matches stated SDK; built-in sessions, callbacks, MCP, eval | ADK blocks a required feature |
| 002 | Cascaded local voice pipeline (default) | Speaker-gated barge-in, privacy, latency control | Gemini Live passes the same benchmarks |
| 003 | Subagents as `AgentTool`s | Orchestrator keeps control; parallel calls | Long handoff dialogues need transfer |
| 004 | Memory = markdown files + index | Editable, diffable, portable | Scale >10k facts |
| 005 | Laptop = host of record; relay = broker only | Local tools/files live on the laptop; relay just queues and forwards | Cloud-lite mode needed |
| 006 | Plugins as subprocess + HTTP API | Isolation, no core interference | Need stronger sandbox (containers) |
| 007 | Policy via callbacks, not prompts | Deterministic safety | — |
| 008 | Electron shell + Python sidecar; same React app on desktop and phone | One UI codebase, native tray/hotkeys/notifications | RAM pressure with Whisper loaded; consider Tauri |
| 009 | Phone → relay server → laptop (outbound WSS from laptop) | Works from anywhere, no open ports, real HTTPS for mic/camera | Privacy concerns → add E2E encryption |
| 010 | opencode as coding harness behind a `CodingBackend` interface; worktree isolation + diff-before-apply | Don't rebuild a mature coding agent; keep safety and evals in Pixel | opencode fails the coding suite or API changes; try native harness (S1) |
