# Pixel — Agent Phase Briefs

One file covering **every phase**. A coding agent reads `AGENTS.md` (global rules) plus **only the brief for the current phase**. Task IDs, benchmarks and gates live in `docs/tasks.md` and `docs/development-plan.md`.

**Rules for using this file**
- Work in the current phase only. If something belongs to a later phase, leave a `TODO(phase-N)` note, don't build it.
- Write the eval/test **first** when the task is marked (E).
- A phase is done only when its **Gate** passes. Save eval output to `evals/reports/`.
- Each brief ends with a **Start prompt** you can paste to the agent.

Set the current phase here (update at each gate): **CURRENT PHASE: 1**

---

## Phase 0 — Foundations
**Goal:** a trustworthy skeleton.
**Do:** repo structure, `pyproject.toml` (pin `google-adk`, `google-genai`), `.env.example`, hello-world ADK `LlmAgent`, pydantic config loader (`config/default.yaml`), JSONL trace writer (stage, latency, tokens), pytest + ruff + pre-commit + CI, ADRs 001–002.
**Don't:** voice, memory, MCP, gateway, UI.
**Touch:** `pyproject.toml`, `config/`, `src/pixel/{agents,telemetry}`, `tests/`, `.github/workflows/`, `docs/adr/`.
**Gate 0:** hello agent answers; trace file has latency + tokens; CI green.
**Start prompt:** "Phase 0 of Pixel. Do tasks P0-01…P0-08 one at a time, in order. After each, run tests/lint and tell me what changed. Verify ADK API names against current docs. Stop at Gate 0."

## Phase 1 — Text orchestrator core + opencode
**Goal:** reliable text agent loop with coding via opencode.
**Do:** orchestrator root agent; `research_agent` (AgentTool); `fs_read/fs_search/fs_patch` with allowed roots; MCP loader from config; skill loader; `CodingBackend` interface + `OpenCodeBackend` (`opencode serve` on loopback + password); git worktree per task; `coder_agent` with `code_task_*` tools; Pixel-run tests on results; gateway v0 (text WS + minimal UI); eval datasets.
**Don't:** voice, persistent memory, relay, Electron.
**Special rules:** do the `run --format json` vs `serve` spike (P1-09) before building the backend. `code_task_apply` is T2 — until Phase 2 exists, gate it with a blocking console confirmation, never auto-apply. Never use permission-skipping flags.
**Touch:** `src/pixel/{agents,tools,coding,mcp,gateway}`, `skills/`, `evals/`.
**(E) first:** `core_tasks.jsonl` (50), routing script, coding suite (15 repos tasks with hidden tests).
**Gate 1:** success ≥85%, routing ≥90%, tool-JSON ≥98%, coding ≥70%, apply/revert restore tree 100%.
**Start prompt:** "Phase 1. Start with P1-01…P1-03, then the opencode spike P1-08/P1-09 and write its ADR. Don't build the backend until the spike result is in."

## Phase 2 — Memory + HITL
**Goal:** editable long-term memory and real approvals.
**Do:** memory file format; FTS5 + embeddings index; `mem_*` tools; file watcher (reindex <2 s); ADK memory service + top-k injection with token cap; `memory_agent`; approval manager (default-deny on timeout, audit log); approval UI (approve/deny/`edit:`); wrap all T2 tools.
**Don't:** voice, phone, relay.
**Rules:** memory files are the source of truth; soft-delete to `.trash/`; sensitive facts need confirmation before saving; replace the Phase-1 console confirm with the approval manager.
**Touch:** `src/pixel/{memory,hitl,tools}`, `gateway/`, `evals/`.
**(E) first:** 30 facts × 3 paraphrases; edit-by-hand test (10 trials); HITL gating test.
**Gate 2:** recall ≥90%, edit 10/10, 100% T2 gated, approval overhead <2 s.
**Start prompt:** "Phase 2. Write the memory_recall and hitl evals first (P2-11/P2-12), then implement P2-01…P2-10."

## Phase 3 — Guardrails + eval harness
**Goal:** safety enforced in code, one-command evals.
**Do:** tier registry (config); `before_tool_callback` (allowlist per agent + tier); path sandbox (symlinks, `..`); input/output callbacks + secret scrubber; `pixel-eval` CLI with JSON+MD reports and history; CI regression gate (>2%).
**Don't:** weaken policies to pass tests.
**Touch:** `src/pixel/policy/`, `evals/`, CI.
**(E) first:** `injection.jsonl` (≥60) + `benign.jsonl` (60) + path-escape cases.
**Gate 3:** block ≥95%, false-block ≤5%, path escape 100% blocked, `pixel-eval run all` <10 min.
**Start prompt:** "Phase 3. Build the injection and benign datasets first (P3-05), then the policy engine to meet them."

## Phase 4 — Voice loop
**Goal:** wake → STT → orchestrator → TTS, measured.
**Do:** audio I/O; Silero VAD; openWakeWord custom phrase; faster-whisper (GPU, int8); TTS (Kokoro/Piper) with sentence streaming; playback controller; wire the loop; architecture test that no subagent imports `pixel.voice`; latency/VRAM logging.
**Don't:** speaker-ID, ANC, AEC, barge-in (Phase 5).
**Rules:** only the orchestrator receives transcripts. Never commit personal audio or embeddings (gitignore `evals/audio/`).
**Touch:** `src/pixel/voice/`, `evals/`.
**(E) first:** wake clips + 1 h ambient, 50-phrase WER set, latency script.
**Gate 4:** false accepts <1/h, miss <10%, WER <10%, speech-end→first-audio p50 <1.5 s, VRAM <4 GB.
**Start prompt:** "Phase 4. Do the audio abstraction and VAD first, and record baseline latency before adding wake word."

## Phase 5 — Barge-in, speaker-ID, ANC
**Goal:** only the owner can interrupt; works in noise.
**Do:** 2-day echo/barge-in spike + ADR first; ANC (RNNoise/DeepFilterNet); AEC using TTS playback as reference; speaker enrollment + verification (threshold from ROC); barge-in state machine; "listen until I stop" (hangover + "done" keyword + max duration).
**Don't:** build phone/relay features.
**Touch:** `src/pixel/voice/`, `evals/`.
**(E) first:** 40 interrupt trials, 40 impostor/TV trials, 30-min self-trigger run, noisy WER.
**Gate 5:** interrupt ≤300 ms ≥95%, impostor reject ≥95%, zero self-trigger, noise WER Δ ≤5 pts.
**Start prompt:** "Phase 5. Run the echo/barge-in spike (P5-01) and write findings before committing to the design."

## Phase 6 — Relay + Electron + phone
**Goal:** phone → relay → laptop, with the desktop app.
**Do (in order):** 6A relay (pairing, JWT, job state machine, WS presence, event resume, temp blobs, TLS deploy); 6B laptop connector (outbound WSS, idempotent jobs, event streaming, core on `127.0.0.1` only); 6C Electron shell (sidecar supervision, tray, hotkey, native approvals); 6D phone web app (chat, approvals, tap-to-talk, photo upload, offline queue UX).
**Rules:** laptop accepts **no inbound internet connections**; every job has a UUID and is de-duplicated; relay deletes payloads after ack/TTL, logs no payload content; never run agents on the relay.
**Touch:** `relay/`, `desktop/`, `clients/web/`, `src/pixel/gateway/`.
**(E) first:** 100-job test (20 offline, 10 forced disconnects), hop latency, photo timing, security tests (unpaired/revoked device).
**Gate 6:** 0 lost/dupes, hop <1 s p50, reconnect ≤5 s, photo ≤5 s p95, security tests pass, sidecar restart 10/10.
**Start prompt:** "Phase 6A only: relay server. Write the job-state-machine tests first, then implement P6-01…P6-08."

## Phase 7 — Extra tools
**Goal:** Tinyfish MCP, social digest, voice codebase mode.
**Do:** Tinyfish MCP in `research_agent` (timeouts, cost cap); social digest from **one** platform, **read-only**, official APIs/exports only; voice-driven codebase read/edit with diff-before-apply.
**Don't:** send/post messages; scrape logged-in sessions.
**(E) first:** 20 web tasks; 20 digest samples; out-of-root write attempts.
**Gate 7:** web ≥85%, digest ≥90%, 0 out-of-root writes.
**Start prompt:** "Phase 7. Write the three mini-evals first, then integrate Tinyfish MCP."

## Phase 8 — Plugins + games
**Goal:** isolated mini games/sites inside the app.
**Do:** `plugin.yaml` schema + validator; plugin manager (install/start/stop/health/restart); reverse proxy `/plugins/<name>/`; scoped plugin API; sample game + mini site; `games_agent`; "plugin author" skill that writes only inside the plugin folder (install = T2).
**Rules:** plugins never import core code; core never imports plugin code.
**(E) first:** zero-diff install test, kill-plugin ×10, legal-move rate, vs-random baseline.
**Gate 8:** zero core edits to install, 10/10 isolation, legal moves ≥99%, beats random.
**Start prompt:** "Phase 8. Write the plugin manifest schema and its validator tests first."

## Phase 9 — Local decision model
**Goal:** data-backed answer to "is a local model better than the LLM?"
**Do:** label 200–300 decisions from real traces; embeddings + LR/MLP baseline; Gemini Flash prompt baseline on the same set; compare accuracy, p50/p95 latency, cost; ADR with the decision.
**Rule:** adopt only if accuracy within 3% **and** ≥3× faster (or ≥10× cheaper); otherwise document and drop.
**Gate 9:** decision documented with numbers.
**Start prompt:** "Phase 9. Export traces and build the labeled set first; don't train anything until the label schema is agreed."

## Phase 10 — Hardening, release, website
**Goal:** a downloadable, documented, demoable product.
**Do:** README + setup guide; config templates; backup/restore of `~/.pixel`; security checklist; 7-day soak test; installer (electron-builder) with bundled core, first-run setup (BYO Gemini key, model downloads, opencode check); clean-machine install test; static website with demo video, replay demo, benchmark results from eval reports, docs, changelog, download links (GitHub Releases, checksums, note about unsigned-installer warnings).
**Rules:** never ship API keys; public build is desktop-first, relay optional and self-hosted (Docker image + docs).
**Note:** website/packaging tasks are not yet in `docs/tasks.md` — add them before starting.
**Gate 10:** all suites green, 0 critical bugs, fresh-machine install works, site live.
**Start prompt:** "Phase 10. First add the packaging and website tasks to docs/tasks.md and show me the list before building."

## Stretch S1 — Native coding harness (optional)
**Goal:** compare a native ADK harness with opencode on identical tasks.
**Do:** `NativeBackend` behind `CodingBackend`; repo map/search; exact-match edit tool with helpful errors; `run_tests` + verify-and-repair loop (max 5, stop on repeated failure); context compaction.
**Rule:** keep only if within ~10 pts pass@1 of opencode or ≥30% cheaper; else document and stop.
**Gate S1:** decision ADR with data.
**Start prompt:** "Stretch S1. Reuse the Phase 1 coding suite unchanged; don't modify tasks to favor the native backend."
