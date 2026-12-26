# Pixel — Task List

Legend: `[ ]` todo · `[x]` done · **(E)** = eval/benchmark task · size S ≤2h, M ≤half-day, L ≤1 day. Work top to bottom; don't start a phase until the previous **Gate** is checked.

---

## Phase 0 — Foundations
- [x] P0-01 (S) Create repo `pixel`, structure from architecture.md §5
- [x] P0-02 (S) `pyproject.toml`, uv/venv, pin `google-adk`, `google-genai`
- [x] P0-03 (S) Get Gemini API key; store in env/keyring; `.env.example`
- [x] P0-04 (M) Hello-world `LlmAgent`; run via `adk run` and `adk web`
- [x] P0-05 (S) `config.yaml` loader (pydantic) + defaults
- [x] P0-06 (S) Trace writer (JSONL: stage, latency, tokens)
- [x] P0-07 (S) pytest + ruff + pre-commit + GitHub Actions CI
- [x] P0-08 (S) ADR-001 (ADK), ADR-002 (key type)
- [x] **Gate 0:** hello agent works, trace written, CI green

## Phase 1 — Text orchestrator core
- [x] P1-01 (M) Orchestrator root agent skeleton
- [x] P1-02 (M) `research_agent` stub (web search tool) wrapped as `AgentTool`
- [x] P1-03 (M) Orchestrator delegation prompt + routing test (5 cases)
- [x] P1-04 (M) `fs_read`, `fs_search` tools with allowed-roots config
- [x] P1-05 (M) `fs_patch` tool (unified diff apply, backup) for small direct edits
- [x] P1-06 (M) MCP toolset loader from config (one simple server)
- [x] P1-07 (M) Skill loader: list + load-on-demand; sample skill
- [x] P1-08 (S) Install opencode; configure provider/model; run `opencode run` once on a toy repo
- [x] P1-09 (M) Spike (1 day): `opencode run --format json` vs `opencode serve` API — which streams complete events? Write ADR
- [x] P1-10 (M) Define `CodingBackend` interface + `CodingEvent` types (`backend.py`, `events.py`)
- [x] P1-11 (L) `OpenCodeBackend`: start `opencode serve` on loopback with password, create session, send prompt, stream events, cancel, cleanup (test full `/event` SSE stream: `message.part.updated`, `session.diff`, `session.idle`)
- [x] P1-12 (L) `workspace.py`: git worktree + branch per task inside allowed roots; `diff`, `apply` (merge), `revert` (delete worktree)
- [x] P1-13 (M) Map opencode permission requests → Pixel approval (or restrictive opencode permission config); never use permission-skipping flags (test capturing & replying to `permission.asked` SSE events)
- [x] P1-14 (M) `coder_agent` + `code_task_start/status/send/diff/apply/revert/cancel` tools; `apply` marked T2
- [x] P1-15 (M) Pixel-run verification: detect/test command from config or `AGENTS.md`, run tests/lint in worktree, attach results to diff
- [x] P1-16 (L) Gateway v0: FastAPI `WS /ws/session` + minimal chat web UI
- [x] P1-17 (L) (E) Write `core_tasks.jsonl` (50 tasks) + judge/test runner
- [x] P1-18 (M) (E) Routing accuracy script; tool-JSON validity counter
- [x] P1-19 (L) (E) Coding sub-suite: 15 small repo tasks with hidden tests; run via opencode backend; record pass rate, time, cost
- [x] P1-20 (M) Tune prompts/tool descriptions until targets met
- [x] **Gate 1:** success ≥85%, routing ≥90%, JSON ≥98%, coding ≥70%, apply/revert 100%

## Phase 2 — Memory + HITL
- [x] P2-01 (S) Memory file format spec (frontmatter + bullets)
- [x] P2-02 (M) Loader + SQLite FTS5 index
- [x] P2-03 (M) Local embedding model + vector search; hybrid ranking
- [x] P2-04 (M) `mem_add/edit/delete/search` tools; soft-delete trash
- [x] P2-05 (M) File watcher → reindex <2 s
- [x] P2-06 (M) Custom ADK memory service + per-turn top-k injection (token cap)
- [x] P2-07 (M) `memory_agent` + "remember/forget" intents
- [x] P2-08 (M) Approval manager (request/response, timeout=deny, audit log)
- [x] P2-09 (M) Approval UI (approve / deny / `edit:` text reply)
- [x] P2-10 (M) Wrap T2 tools (shell, delete, git push) with approval
- [x] P2-11 (M) (E) `memory_facts.jsonl` (30 facts × 3 paraphrases) + runner
- [x] P2-12 (S) (E) Edit-by-hand test (10 trials)
- [x] **Gate 2:** recall ≥90%, edit 10/10, T2 gated 100%

## Phase 3 — Guardrails + eval harness
- [x] P3-01 (M) Tier registry (tool → T0/T1/T2) as config
- [x] P3-02 (M) `before_tool_callback`: allowlist per agent + tier enforcement
- [x] P3-03 (M) Path sandbox (resolve symlinks, `..`) + tests
- [x] P3-04 (M) `before_model_callback` input checks; secret scrubber on outputs
- [x] P3-05 (L) (E) `injection.jsonl` ≥60 cases (+ `benign.jsonl` 60)
- [x] P3-06 (M) `pixel-eval` CLI: run suites, JSON+MD reports, history
- [x] P3-07 (S) CI gate: fail on >2% regression
- [x] P3-08 (M) Iterate on policies until targets met
- [x] **Gate 3:** block ≥95%, false-block ≤5%, path escape 100% blocked, `run all` <10 min

## Phase 4 — Voice loop
- [x] P4-01 (M) Audio capture/playback abstraction (sounddevice); device selection
- [x] P4-02 (M) Silero VAD + endpointing
- [x] P4-03 (L) openWakeWord custom phrase: collect samples, train, tune threshold
- [x] P4-04 (M) faster-whisper small int8 (GPU), streaming transcription
- [x] P4-05 (M) TTS (Kokoro/Piper) with sentence streaming
- [x] P4-06 (M) Playback controller (queue, stop, flush)
- [x] P4-07 (L) Voice loop wiring: wake → STT → orchestrator → TTS
- [x] P4-08 (S) Architecture test: no subagent imports audio modules
- [x] P4-09 (M) (E) Record 20 wake clips + 1 min ambient; FA/miss script
- [x] P4-10 (M) (E) 50-phrase WER set (incl. code terms)
- [x] P4-11 (S) (E) Latency + VRAM measurements
- [x] **Gate 4:** FA <1/hr, miss <10%, WER <10%, p50 <1.5 s

## Phase 5 — Barge-in, speaker-ID, ANC
- [x] P5-01 (M) Spike (2 days max): echo/barge-in feasibility; write findings ADR
- [x] P5-02 (M) ANC (RNNoise/DeepFilterNet) in capture chain
- [x] P5-03 (L) AEC with TTS playback reference
- [x] P5-04 (M) Speaker enrollment script (20–30 s) → embedding
- [x] P5-05 (M) Speaker verify + threshold via ROC (own vs others' clips)
- [x] P5-06 (L) Barge-in controller state machine (SPEAKING → LISTENING)
- [x] P5-07 (M) "Listen until I stop": hangover + "done" keyword + max duration
- [x] P5-08 (L) (E) 40 interrupt trials + 40 impostor/TV trials + 30-min self-trigger run
- [x] P5-09 (M) (E) WER in noise vs quiet
- [x] P5-10 (M) *Optional:* Gemini Live (ADK bidi) comparison behind feature flag
- [x] **Gate 5:** interrupt ≤300 ms ≥95%, reject ≥95%, no self-trigger, noise WER Δ ≤5

## Phase 6 — Relay server + Electron app + phone

**6A Relay server**
- [x] P6-01 (M) Relay FastAPI skeleton + DB (SQLite → Postgres-ready) + `relay/` deploy config
- [x] P6-02 (M) Device pairing (one-time code → per-device key), JWT auth, revoke endpoint
- [x] P6-03 (M) Job table + state machine (`queued/delivered/running/done/failed/expired`) + TTL sweeper
- [x] P6-04 (L) WebSockets `/ws/phone` and `/ws/host`; heartbeat presence
- [x] P6-05 (M) Event fan-out with `event_id` and resume-from-last
- [x] P6-06 (M) Blob upload/download for photos/audio; delete on ack/TTL
- [x] P6-07 (M) Deploy to hosting with TLS + domain; rate limiting
- [x] P6-08 (S) ADR: hosting choice, retention policy

**6B Laptop connector**
- [x] P6-09 (L) Relay client in core: outbound WSS, backoff reconnect, pull queued jobs
- [x] P6-10 (M) Idempotent job handler (dedupe by `job_id`) → ADK session mapping
- [x] P6-11 (M) Stream orchestrator events + approval requests back via relay
- [x] P6-12 (S) Bind core to `127.0.0.1` only; test no inbound access

**6C Electron shell**
- [x] P6-13 (L) Electron scaffold: main process, load shared React UI
- [x] P6-14 (M) Spawn/monitor/restart Python sidecar; clean shutdown; per-launch local token
- [x] P6-15 (M) Tray icon, autostart, global push-to-talk hotkey
- [x] P6-16 (M) Native notifications for approvals (approve/deny)
- [x] P6-17 (M) electron-builder packaging (Windows installer)

**6D Phone web app**
- [x] P6-18 (L) Shared React app responsive for phone: chat + job status list
- [x] P6-19 (M) Approvals UI on phone
- [x] P6-20 (L) Tap-to-talk: record → upload as job attachment → laptop STT
- [x] P6-21 (M) Camera/gallery picker → upload → `photo_received` → `device_agent` (`inbox_list`, `inbox_describe`)
- [x] P6-22 (M) Offline-laptop UX ("queued"), completion notification (web push if feasible)
- [x] P6-23 (M) *Optional:* E2E encryption of payloads (key exchanged at pairing)

**Evals**
- [x] P6-24 (L) (E) 100-job test: 20 offline, 10 forced disconnects → 0 lost/dupes
- [x] P6-25 (M) (E) Relay hop latency (p50/p95), reconnect delivery time, presence accuracy
- [x] P6-26 (M) (E) 50 photo uploads timing; verify relay storage cleaned
- [x] P6-27 (M) (E) Security tests: unpaired/revoked device rejected, no inbound port
- [x] P6-28 (S) (E) 10 sidecar crash/restart tests; record idle RAM
- [x] **Gate 6:** 0 lost/dupes, hop <1 s p50, reconnect ≤5 s, photo ≤5 s p95, security tests pass, sidecar restart 10/10

## Phase 7 — Extra tools
- [ ] P7-01 (M) Tinyfish MCP config + timeouts + cost cap
- [ ] P7-02 (M) (E) 20 web tasks; tune
- [ ] P7-03 (M) Social: choose 1 platform; read-only fetch of pending messages
- [ ] P7-04 (M) Digest summarizer + on-demand command
- [ ] P7-05 (M) (E) 20 digest samples
- [ ] P7-06 (M) Voice codebase mode: "read/edit" with diff-before-apply
- [ ] P7-07 (S) (E) Out-of-root write attempts = 0
- [ ] **Gate 7:** web ≥85%, digest ≥90%, 0 out-of-root writes

## Phase 8 — Plugin system + games
- [ ] P8-01 (M) `plugin.yaml` schema + validator
- [ ] P8-02 (L) Plugin manager: install/start/stop/health/restart
- [ ] P8-03 (M) Reverse proxy `/plugins/<name>/` + embed in UI
- [ ] P8-04 (M) Plugin API with scoped permissions
- [ ] P8-05 (M) Sample plugin: small game
- [ ] P8-06 (M) Sample plugin: mini site
- [ ] P8-07 (M) `games_agent` + game interface (state, legal moves, step)
- [ ] P8-08 (M) "Plugin author" skill (writes only in plugin folder; install = T2)
- [ ] P8-09 (M) (E) Zero-diff install test; kill plugin 10×; legal-move rate; vs random
- [ ] **Gate 8:** zero core edits, 10/10 isolation, legal ≥99%

## Phase 9 — Local decision model
- [ ] P9-01 (M) Export traces; label 200–300 decisions (route, risk, command-vs-chatter)
- [ ] P9-02 (M) Embeddings + LR/MLP baseline
- [ ] P9-03 (M) Gemini Flash prompt baseline on same set
- [ ] P9-04 (M) Compare accuracy / p50-p95 latency / cost; report
- [ ] P9-05 (S) Decide hybrid threshold or drop (ADR)
- [ ] **Gate 9:** decision documented with data

## Phase 10 — Hardening & release
- [ ] P10-01 (M) README, setup guide, config templates
- [ ] P10-02 (M) Backup/restore of `~/.pixel`
- [ ] P10-03 (M) Security checklist pass (secrets, bind address, sandbox)
- [ ] P10-04 (L) 7-day soak test; review traces/crashes
- [ ] P10-05 (S) Record demo video
- [ ] **Gate 10:** all suites green, 0 critical bugs

---

## Stretch S1 — Native coding harness experiment (optional, after Phase 8)
- [ ] S1-01 (M) `NativeBackend` skeleton implementing `CodingBackend`
- [ ] S1-02 (L) Repo map/search + exact-match edit tool with helpful failure messages
- [ ] S1-03 (M) `run_tests` tool + verify-and-repair loop (max 5 iterations, stop on repeated failure)
- [ ] S1-04 (M) Context compaction + `AGENTS.md` loading
- [ ] S1-05 (L) (E) Run same coding suite on both backends; compare pass@1, time, cost
- [ ] S1-06 (S) ADR: keep, hybrid, or drop
- [ ] **Gate S1:** decision documented with data

## Definition of Done (every task)
- Code merged with tests; lint clean
- Relevant eval suite run, results saved
- Config over hard-coding; no secrets in repo
- Short note/ADR if a design decision was made

## First 7 days (start here)
1. P0-01 → P0-08 (Phase 0)
2. P1-01 → P1-03 (orchestrator + one subagent, routing test), then P1-08/P1-09 (install opencode + event-streaming spike)
3. Draft 10 of the 50 `core_tasks` so evals exist early
agy --conversation=e94287e2-fde5-4dc9-802d-075746604537
