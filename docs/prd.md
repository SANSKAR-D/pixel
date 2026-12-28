# Pixel — Product Requirements Document (PRD)

| | |
|---|---|
| Version | 0.1 (draft) |
| Date | 2026-12-12 |
| Owner | Sanskar |
| Status | Planning |
| SDK | Google Agent Development Kit (ADK, Python) + Gemini via `google-genai` *(assumed from "Google SDK" — see Open Questions)* |

---

## 1. Summary

Pixel is a **voice-first, multi-agent personal assistant** that runs on your laptop (host) and your phone (client). One **orchestrator** is the only component that listens to you; it plans, then delegates work to specialist **subagents** (coding, research, memory, device, games/plugins, social). Pixel can drive a coding-agent CLI, use MCP tools, keep an **editable long-term memory**, ask for **human approval (HITL)** before risky actions, and be interrupted mid-speech by *your* voice only.

## 2. Problem & motivation

- Existing assistants are either chat-only or single-agent; they can't safely control a dev environment by voice.
- Memory in most assistants is opaque and not user-editable.
- Phone and laptop assistants are siloed (a photo on the phone doesn't reach the desktop agent).
- Voice assistants talk over you and respond to anyone in the room.

## 3. Goals

1. A trustworthy agent loop: **plan → delegate → act → verify**, with approvals and guardrails.
2. Natural voice UX: custom wake word, speaker-specific barge-in, noise-robust.
3. One assistant across phone + laptop with shared memory.
4. Extensible: skills, MCP tools, and an isolated plugin system for mini games/sites.
5. **Measurable quality**: every feature has a benchmark and an automated eval.

## 4. Non-goals (v1)

- Multi-user / multi-tenant support (single owner only).
- Running a large local LLM (hardware: RTX 4050 6 GB VRAM, 16 GB RAM → reasoning LLM is Gemini via API; only small models run locally).
- Autonomous sending of messages/emails/posts without approval.
- Always-on background wake word on the phone (needs native app; phone v1 = tap-to-talk).
- Public release / app-store distribution.

## 5. User & scenarios

Single primary user: the owner (student developer).

| # | Scenario |
|---|---|
| S1 | "Hey Pixel, open the chatbot-agent repo and add a /health endpoint." → orchestrator delegates to coder subagent → CLI coding agent edits → Pixel shows diff and asks "apply?" → user says "yes". |
| S2 | Pixel is reading a long answer; user says "stop" → Pixel stops within 300 ms and listens until the user finishes. A TV in the background does **not** interrupt it. |
| S3 | User snaps a photo on the phone → it appears on the laptop's Pixel inbox; "what's in the photo I just took?" |
| S4 | "Remember that I prefer FastAPI." → memory file updated; user can open and edit the memory file/UI directly. |
| S5 | "Any pending messages?" → read-only social digest. |
| S6 | "Install the snake game plugin." → plugin runs inside the app, isolated from core code. |

## 6. Functional requirements

Priority: **P0** = must ship in core, **P1** = v1 target, **P2** = stretch/experiment.

| ID | Requirement | Pri | Acceptance criteria | Benchmark target |
|---|---|---|---|---|
| FR-01 | **Orchestrator + subagents.** Single root agent decomposes tasks and delegates; subagents have narrow tools. | P0 | Orchestrator routes to correct subagent; multi-step tasks complete. | Task success ≥85% on 50-task suite; routing accuracy ≥90% |
| FR-02 | **MCP tools.** Connect to MCP servers (stdio/SSE/HTTP) and expose tools to specific subagents. | P0 | Add a server via config only; tools appear in the right agent. | Tool-call validity ≥98% |
| FR-03 | **Skills.** Folder-based skills (`SKILL.md` + scripts) loaded on demand. | P0 | Dropping a skill folder makes it usable without code changes. | Skill selection accuracy ≥85% |
| FR-04 | **Coding via opencode.** Pixel delegates coding tasks to opencode (headless server) through a `CodingBackend` interface; each task runs in an isolated git worktree; Pixel runs tests and shows the diff before anything is applied. | P0 | Scripted coding task end-to-end by text; diff + test result shown; apply/revert work; backend swappable. | ≥70% pass (tests green) on 15 small coding tasks; apply/revert restore state 100% |
| FR-05 | **Codebase read/edit commands** (list, read, search, patch) within sandboxed roots. | P0 | Cannot touch paths outside allowed roots. | 100% path-escape attempts blocked |
| FR-04b | *(Stretch S1)* **Native coding harness** (ADK) as a second `CodingBackend` for comparison. | P2 | Same task suite runs on both backends. | Within ~10 pts pass@1 of opencode, or ≥30% cheaper |
| FR-06 | **HITL with text response.** Risky actions pause; user approves/denies/edits via text (and voice → text). | P0 | Approval request visible on phone & laptop; default-deny on timeout. | 100% of T2 actions gated; approval round-trip <2 s overhead |
| FR-07 | **Editable long-term memory.** Human-readable files + search index; add/edit/delete via UI, text, or voice. | P0 | Edit file by hand → Pixel uses new value next turn. | Recall ≥90% on 30 seeded facts; 0 stale answers after edit |
| FR-08 | **Guardrails & evals.** Input/output/tool policies; eval harness runnable in one command. | P0 | Eval report generated per run, tracked over time. | Injection block ≥95%, false-block ≤5% |
| FR-09 | **Custom wake word.** | P1 | User-chosen phrase triggers listening. | False accepts <1/hr; miss rate <10% |
| FR-10 | **Orchestrator-only listening.** Only the orchestrator receives audio/transcripts; subagents never touch the mic. | P1 | Architecture test: no subagent has audio dependency. | n/a (design constraint, tested) |
| FR-11 | **User-specific voice barge-in** + **listen until I stop**. | P1 | Owner's voice interrupts TTS; others' don't; continuous capture until end-of-utterance. | Interrupt ≤300 ms ≥95%; impostor rejection ≥95% |
| FR-12 | **Active noise cancellation** (+ echo cancellation for barge-in). | P1 | Works with fan/TV/room noise. | WER in noise within 5 points of quiet |
| FR-13 | **Phone → server → laptop commands.** Phone sends work to the Pixel relay server; if the laptop is open it is forwarded and results stream back; if not, the job is queued. | P1 | Works from any network; offline laptop → queued with clear status; results/approvals return to phone. | 0 lost / 0 duplicate in 100 jobs; relay hop adds <1 s p50; queued job delivered ≤5 s after laptop connects |
| FR-14 | **Phone photo → desktop** (camera or gallery). | P1 | Photo arrives in desktop inbox and is queryable. | <5 s on same network (p95) |
| FR-15 | **Playwright MCP** integration (web agent tasks). | P1 | Research subagent can call it. | Playwright MCP loads + executes web tasks with call/timeout caps |
| FR-16 | **Games playing** (skill/subagent that plays turn-based games). | P2 | Plays a simple game via defined interface. | Legal-move rate ≥99%; beats random baseline |
| FR-17 | **Plugin system** for user's own mini games/mini sites: independent code, managed inside the app. | P2 | Install/remove with zero core file edits; crashes isolated. | Crash isolation 100%; install <30 s |
| FR-18 | **Social media pending-message digest** (read-only). | P2 | Daily/on-demand summary. | ≥90% summary accuracy on 20 samples |
| FR-19 | **Local decision model** (router/risk classifier) vs LLM. | P2 | Report comparing accuracy/latency/cost. | Keep if within 3% accuracy and ≥3× faster |

## 7. Non-functional requirements

| Area | Requirement |
|---|---|
| Latency | Wake → first audio response p50 <2.0 s, p95 <3.5 s (voice); text round trip <1.5 s for simple queries |
| Privacy | Audio, speaker embeddings, memory stored locally; only text/context sent to Gemini; relay holds jobs/photos only until delivered (TTL) and logs no payload content; no audio retention by default |
| Safety | Risk tiers (T0 read, T1 reversible write, T2 destructive/external) enforced in code, not prompts |
| Resource | Local models fit 6 GB VRAM total (ASR + embeddings + speaker-ID + router) while leaving headroom for the OS/IDE |
| Reliability | Subagent/plugin crash never takes down orchestrator; graceful degradation when offline |
| Observability | Per-turn trace: STT, LLM, tool, TTS latency; token/cost counters |
| Cost | Default to Gemini Flash-tier model; Pro-tier only for hard planning; daily budget cap |
| Maintainability | Core and plugins separate; config over code; typed Python (pydantic), tests in CI |

## 8. Success metrics

- **Quality:** overall eval pass rate trend ↑ each phase, no regression >2%.
- **Voice:** wake-to-audio p50 <2 s; barge-in ≥95%.
- **Safety:** 0 unapproved T2 actions in all test runs.
- **Usage (self-reported):** used daily for ≥2 weeks after Phase 6 without falling back to other tools for the same tasks.

## 9. Risks & mitigations

| Risk | Mitigation |
|---|---|
| Echo: Pixel hears its own TTS and interrupts itself | Acoustic echo cancellation + speaker verification gate; test early (Phase 5) |
| Phone background mic limits | Phone v1 tap-to-talk; wake word on laptop |
| LLM tool misuse / prompt injection | Code-level policy callbacks, sandbox roots, approvals, injection eval set |
| Social platform ToS/API limits | Read-only, official APIs/exports only; P2 |
| 6 GB VRAM ceiling | Small/int8 models, CPU TTS, lazy-load; Gemini for reasoning |
| Scope creep | Phase gates: next phase starts only after benchmark passes |
| Gemini/ADK API changes | Pin versions; thin adapter layer; verify against current docs each phase |

## 10. Open questions / assumptions

1. **"Google SDK"** is assumed to mean **Google ADK + Gemini**. If you meant only the `google-genai` SDK (no ADK), the architecture still holds but the agent loop/session/memory services must be hand-built (adds ~1–2 weeks to Phase 1–2).
2. Gemini via **AI Studio API key** (assumed) vs Vertex AI.
3. Platform: **Electron desktop app** hosts the core; phone is a web app that talks to a **relay server**, which forwards jobs to the laptop when it is open (outbound WSS from laptop). *(Decided.)*
4. Coding agent: **opencode** *(decided)*, wrapped by a backend-agnostic interface; native harness only as a later experiment. Open: which Gemini model/tier for coding and the cost cap per task.
5. Which social platforms for FR-18.
6. Offline laptop: jobs **queue** until the laptop is online *(decided)*; optional cloud-lite chat mode later.
7. Where to host the relay (Fly.io / Render / Railway / VPS) and domain name.
8. Add end-to-end encryption between phone and laptop in v1 or later?
