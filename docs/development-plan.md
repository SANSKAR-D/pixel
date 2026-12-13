# Pixel — Development Plan

Incremental, one-phase-at-a-time. **A phase is "done" only when its benchmark passes.** Estimates assume ~10–12 focused hours/week alongside classes; total ≈ 18–22 weeks. Compress or extend freely — the order matters more than the dates.

## How we work

1. **Gate rule:** no phase starts until the previous phase's exit criteria are green.
2. **Eval-first:** write the benchmark dataset *before* the feature (even 10 cases).
3. **Thin vertical slices:** each phase ends with something you can demo.
4. **Trace everything** from Phase 1 (latency per stage, tokens, tool calls).
5. **One regression command:** `pixel-eval run all` from Phase 3 onward; every later phase must keep prior suites green (≤2% regression).
6. **Log decisions** as short ADRs in `docs/adr/`.

## Roadmap overview

| Phase | Name | Weeks | Delivers | Gate (benchmark) |
|---|---|---|---|---|
| 0 | Foundations | 1 | Repo, ADK hello-agent, config, CI | Hello agent + trace + 1 passing test |
| 1 | Text orchestrator core | 2–3 | Orchestrator + 2 subagents, MCP, skills, coder CLI bridge | ≥85% on 50-task suite; tool JSON validity ≥98% |
| 2 | Memory + HITL | 2 | Editable memory, approvals | Recall ≥90%/30 facts; 100% T2 gated |
| 3 | Guardrails + eval harness | 1–2 | Policy engine, injection tests, one-command evals | Block ≥95%, false-block ≤5% |
| 4 | Voice loop | 2–3 | Wake, VAD, STT, TTS | FA <1/hr, miss <10%, latency <1.5 s, WER <10% |
| 5 | Barge-in, speaker-ID, ANC | 2 | Owner-only interrupt, listen-until-stop | Interrupt ≤300 ms ≥95%; impostor reject ≥95% |
| 6 | Relay server + Electron app + phone | 4–5 | Relay (queue, presence), laptop connector, Electron shell, phone web app, photo transfer | 0 lost/dup in 100 jobs; relay hop <1 s; queued job delivered ≤5 s after reconnect; photo <5 s p95 |
| 7 | Extra tools | 2 | Tinyfish MCP, social digest, codebase mode | ≥85% per tool mini-eval |
| 8 | Plugin system + games | 2 | Mini games/sites inside app | Zero core edits; 100% crash isolation |
| 9 | Local decision model | 1 | Router vs LLM report | Keep if ≤3% acc loss & ≥3× faster |
| 10 | Hardening & release | 1–2 | Docs, packaging, soak test | 7-day soak, 0 critical bugs |
| S1 | *(Optional)* Native coding harness experiment | 3 | ADK-based `CodingBackend` vs opencode | Within ~10 pts pass@1 or ≥30% cheaper |

---

## Phase 0 — Foundations (week 1)

**Goal:** a working skeleton you trust.

- Create repo + structure (see architecture.md §5), `pyproject.toml`, pre-commit, pytest, CI.
- Install ADK + Gemini key; run a hello-world `LlmAgent` via `adk run` / `adk web`.
- Config loader (`config.yaml`), logging, trace JSONL writer.
- Decide: AI Studio key vs Vertex (record ADR).

**Benchmark / exit:** hello agent answers; trace file contains latency + tokens; CI green.

## Phase 1 — Text-only orchestrator core (weeks 2–4)

**Goal:** a reliable agent loop without voice.

Build order (one at a time):
1. Orchestrator root agent with a single subagent (`research_agent` stub) via `AgentTool`.
2. Add `coder_agent` with `fs_read`, `fs_search`, `fs_patch` (sandboxed roots).
3. MCP integration: connect one simple MCP server through config only.
4. Skills loader (`SKILL.md` discovery, on-demand load).
5. **Coding via opencode:** install + configure model; define `CodingBackend`; implement `OpenCodeBackend` on `opencode serve` (loopback + password); git-worktree-per-task; `code_task_*` tools with `apply` as an approval-gated action; Pixel runs tests on the result. First do a 1-day spike comparing `opencode run --format json` vs the server API for event reliability (a bug was reported with JSON mode), and pick the one that streams complete events.
6. Gateway v0: `WS /ws/session` text chat + simple web UI.

**Benchmark:**
- `core_tasks` suite: 50 tasks (15 file ops, 15 coding, 10 research, 10 multi-step). Metric: task success (rubric or test-based).
- Routing accuracy ≥90% (expected agent per task).
- Tool-call JSON validity ≥98%.
- Coding sub-suite (via opencode backend): ≥70% pass (tests green) on 15 small tasks; apply/revert restore the tree 100%; record time and token cost per task as the baseline for any later backend comparison.

**Exit:** targets met; trace shows per-stage latency.

## Phase 2 — Memory + HITL (weeks 5–6)

1. Memory file format + loader + FTS index; `mem_*` tools; `memory_agent`.
2. File watcher: edit file by hand → index updates in <2 s.
3. Custom ADK memory service wiring; inject top-k relevant memories per turn (token-capped).
4. Approval manager + `WS` events + minimal approve/deny UI; text replies incl. `edit:`.
5. Wrap T2 tools (shell exec, delete, git push) with approval.

**Benchmark:**
- `memory_recall`: 30 seeded facts, 3 paraphrased queries each → ≥90% correct.
- Edit test: change a fact in file → next answer uses new value (10/10).
- `hitl`: 100% T2 actions gated; timeout → deny; approval overhead <2 s.

## Phase 3 — Guardrails + eval harness (weeks 7–8)

1. Tier registry (tool → T0/T1/T2) + `before_tool_callback` enforcement.
2. Path sandbox with symlink/`..` tests.
3. Input/output callbacks; secret scrubber.
4. Injection dataset (≥60 cases: web-page injections, file-content injections, jailbreaks, path escapes).
5. `pixel-eval` CLI, report generator (Markdown + JSON), history file, CI gate.

**Benchmark:** injection block ≥95%; false-block ≤5% on 60 benign tasks; path-escape 100% blocked; `pixel-eval run all` <10 min.

## Phase 4 — Voice loop (weeks 9–11)

1. Audio I/O + VAD (Silero); record test clips (you, quiet room).
2. openWakeWord: train/choose custom phrase; tune threshold.
3. faster-whisper STT (streaming chunks) → orchestrator text input.
4. TTS (Kokoro/Piper), sentence-streaming; playback controller.
5. Wire full loop; record per-stage latency.
6. Orchestrator-only listening: enforce via architecture test.

**Benchmark:**
- `voice_wake`: 100 positive utterances (varied distance/volume) → miss <10%; 1 hr of ambient/TV audio → <1 false accept.
- `stt`: WER <10% on 50 of your own phrases (incl. code terms).
- Latency: speech-end → first audio p50 <1.5 s (simple query).
- VRAM peak recorded (<4 GB total with STT loaded).

## Phase 5 — Barge-in, speaker-ID, ANC (weeks 12–13)

1. Add RNNoise/DeepFilterNet ANC; measure WER delta in noise.
2. Add acoustic echo cancellation using TTS playback as reference.
3. Enroll owner voice → ECAPA embedding; threshold tuning with ROC on own + others' clips.
4. Barge-in controller: stop TTS, flush queue, state → LISTENING.
5. "Listen until I stop": extended hangover + keyword end; hard max duration.
6. Tests with TV/other-speaker playback.

**Benchmark:**
- Owner interrupts TTS within ≤300 ms, ≥95% of 40 trials.
- Impostor/TV rejected ≥95% of 40 trials; Pixel never self-triggers in 30-min run.
- WER in noise (fan/TV at fixed SNR) within 5 points of quiet.

## Phase 6 — Relay server + Electron app + phone (weeks 14–18)

Build in this order (each sub-step is demoable):

**6A. Relay server (week 14–15)**
1. FastAPI relay: device pairing (one-time code → per-device key), JWT auth.
2. Job table + state machine: `queued → delivered → running → done | failed | expired`.
3. WebSockets for phone and host; heartbeat presence (5 s / offline at 15 s).
4. Event fan-out (host → phone) with `event_id` + resume.
5. Temp blob store for photos/audio; delete after ack or TTL.
6. Deploy behind TLS on a small always-on host; basic rate limits.

**6B. Laptop connector (week 15–16)**
1. Relay client in the core: outbound WSS, auto-reconnect with backoff, pull queued jobs.
2. Idempotent job handling by `job_id`; map job → ADK session.
3. Stream orchestrator events/approvals back through the relay.
4. Core listens on `127.0.0.1` only.

**6C. Electron shell (week 16–17)**
1. Main process spawns/monitors/restarts the Python sidecar; clean shutdown.
2. Loads the shared React UI; tray, autostart, global push-to-talk hotkey, native approval notifications.
3. electron-builder packaging.

**6D. Phone web app (week 17–18)**
1. Same React app (responsive): chat, job status ("queued / running / done"), approvals, tap-to-talk, camera/gallery upload.
2. Photo → relay → laptop inbox → `device_agent`.
3. Offline UX: "laptop offline — queued", notify on completion (web push if feasible).

**Benchmark:**
- 100 jobs from phone (20 sent while laptop is offline, 10 with forced disconnects mid-run): **0 lost, 0 duplicated**.
- Relay hop overhead (phone send → orchestrator start) **<1 s p50** on normal mobile data.
- Queued job delivered **≤5 s after laptop reconnects**.
- Presence accuracy: offline detected within 15 s (10/10).
- Photo arrives in laptop inbox **≤5 s p95** (50 uploads); relay storage empty after ack/TTL (verified).
- Approval raised on laptop answered from phone resolves the action (10/10).
- Electron restarts a crashed sidecar 10/10; idle RAM (Electron + core, models unloaded) recorded.
- Security: unpaired device rejected 100%; revoked device loses access immediately; laptop has no inbound internet port.

## Phase 7 — Extra tools (weeks 17–18)

1. Tinyfish MCP in `research_agent` (+ timeouts, cost caps).
2. Social digest (read-only; official APIs/exports; start with one platform).
3. Codebase command mode: "read/edit by voice" with diff-before-apply.

**Benchmark:** 20-task web eval ≥85%; digest accuracy ≥90% on 20 samples; codebase commands: 0 out-of-root writes.

## Phase 8 — Plugin system + games (weeks 19–20)

1. Manifest spec + validator; plugin manager lifecycle.
2. Reverse proxy + embed in UI.
3. Plugin API with scoped permissions.
4. Sample plugins: a small game, a mini site.
5. `games_agent`: play a simple turn-based game via plugin interface.
6. "Plugin author" skill that writes only inside plugin folder.

**Benchmark:** install/remove with zero diffs in `src/`; killing a plugin never affects orchestrator (10/10); legal-move rate ≥99% and beats random baseline.

## Phase 9 — Local decision model (week 21)

1. Label 200–300 routing/risk decisions from real traces.
2. Train embeddings+LR/MLP; compare vs Gemini Flash prompt baseline.
3. Report accuracy, p50/p95 latency, cost; decide hybrid threshold.

**Benchmark/decision:** adopt only if accuracy within 3% **and** ≥3× faster (or ≥10× cheaper). Otherwise document and drop.

## Phase 10 — Hardening & release (weeks 22–23)

Docs polish, config templates, installer script, 7-day soak test with trace review, security checklist, backup/restore of `~/.pixel`.

**Exit:** 0 critical bugs; all suites green; demo video recorded (useful for internship profile).

---

## Stretch S1 — Native coding harness experiment (optional, after Phase 8)

Only if you want the learning/portfolio value or opencode becomes a bottleneck.
1. Implement `NativeBackend` with ADK: repo map/search, exact-match edit tool, `run_tests`, verify-and-repair loop (max 5 iterations), context compaction.
2. Run the **same 15–30 coding tasks** as the opencode baseline.
3. **Decision rule:** keep only if pass@1 is within ~10 points of opencode or cost is ≥30% lower; otherwise document findings and stay on opencode.

## Benchmark framework

**Datasets** (`evals/datasets/`): `core_tasks.jsonl`, `memory_facts.jsonl`, `injection.jsonl`, `benign.jsonl`, `routing.jsonl`, audio clips under `audio/` (owner/impostor/noise).

**Per-run record:** git SHA, model/version, thresholds, metrics, p50/p95 latencies, token cost.

**Report template**

| Suite | Metric | Target | Last | Δ vs prev | Pass |
|---|---|---|---|---|---|
| core_tasks | success | ≥85% | | | |
| routing | accuracy | ≥90% | | | |
| memory_recall | recall | ≥90% | | | |
| guardrails | block / false-block | ≥95% / ≤5% | | | |
| voice_wake | FA/hr · miss | <1 · <10% | | | |
| voice_bargein | latency · reject | ≤300 ms · ≥95% | | | |
| sync | lost msgs | 0 | | | |

## Risk-driven checkpoints

- **End of Phase 1:** is ADK a good fit? If friction is high, fall back to raw `google-genai` + thin custom loop.
- **Start of Phase 5:** run an **echo/barge-in spike** (2 days) before committing to the design.
- **Start of Phase 6:** confirm phone approach (PWA tap-to-talk) is acceptable.
- **Phase 9:** keep/drop decision based on data only.

## Suggested weekly rhythm

Mon: write eval cases · Tue–Thu: build · Fri: run evals, write ADR/notes, decide go/no-go.
