# Product

<!-- impeccable:product-schema 1 -->

## Platform

web

## Users

- **Primary user:** Single personal owner using Pixel across their laptop (Electron desktop app + standalone floating voice overlay) and mobile browser (phone web client connected through the Pixel Relay).
- **Job to be done:** Delegate research, coding, memory, and device tasks by text, voice, or photo attachment from either desk or phone, with explicit human approval for risky/external actions.

## Product Purpose

Pixel is a voice-first, multi-agent personal assistant whose core runs locally on the owner's laptop (`127.0.0.1:8000`) while remaining reachable remotely from a paired phone through a Render-hosted relay (`pixel-relay`). Success means fast, reliable task execution across desktop, phone, and hands-free voice overlay without exposing inbound ports on the laptop.

## Positioning

- **Local-first core with zero inbound internet ports:** Laptop core connects outbound to the relay; memory files (`~/.pixel/memory/*.md`) remain local source of truth.
- **Orchestrator-only listening & code-enforced policy:** One ADK root orchestrator delegates to specialist subagents (`coder_agent`, `research_agent`, `memory_agent`, `device_agent`) with T0/T1/T2 risk tiers and human-in-the-loop approval enforced in Python callbacks.
- **Separated voice overlay:** Hands-free `"Hey Pixel"` wake-word + speaker verification runs in a standalone top-center Mac-notch overlay (`npm run overlay`) without interfering with the Desktop chat app.

## Operating Context

- **Desktop chat (`desktop/main.js` + `clients/web`):** Electron shell hosting React + TypeScript chat, thread history (`localStorage`), T2 approval cards, photo/mic upload (`/local/upload`), Voice Overlay History, and Phone Sessions views.
- **Phone client (`clients/web` via `relay/`):** Mobile-web PWA/browser UI paired via 8-char code, supporting text, tap-to-talk audio, photo+caption jobs, job queue management, and optional E2EE (`e2ee:v1:` over HTTPS).
- **Voice Overlay (`src/pixel/voice/overlay.py` + `desktop/overlay.js`):** Standalone `340×40` / `340×260` always-on-top notch window with `OpenWakeWord`, Silero/Energy VAD, `FasterWhisperSTT`, `KokoroTTS`, and persistent `~/.pixel/voice_overlay_history.json`.

## Capabilities and Constraints

- **Stack:** Python 3.11+ (`google-adk`, `google-genai`, FastAPI, SQLite/Neon Postgres), React 19 + TypeScript + Vite + Tailwind CSS v4 (`shiki`, `lucide-react`, Kokonut UI `ai-loading` / `ai-text-loading` / `ai-tool-approval` / `ai-diff-review`), Electron 33.
- **Trust & safety:** Core binds `127.0.0.1` only; T2 actions (`run_shell`, `code_task_apply`, etc.) require explicit approval; filesystem access restricted to configured `allowed_roots`.
- **Browser Web Crypto constraint:** E2EE (`crypto.subtle`) requires HTTPS or `localhost` — plain LAN `http://` requires leaving `RELAY_E2E_KEY` unset.

## Brand Commitments

- **Wordmark:** Crisp `19×5` pixel-grid `PIXEL` SVG wordmark (`shapeRendering="crispEdges"`) and `3×5` pixel `P` app icon.
- **Binding color palette:**
  - Frame / Sidebar / Right Rail / Titlebar: Deep Obsidian `#111113`
  - Elevated Chat Canvas: Dark Slate `#17171a` with subtle `rgba(255, 255, 255, 0.06)` border
  - Composer / Cards: Surface `#1f1f23` and Raised `#232327`
  - Primary Accent / New Chat / Send / Active Indicator: Mint Green `#9ef09a` with `#111113` ink
  - Text: Primary `#ececef`, Muted `#8e8e93`
  - Danger / Offline / Stop / Error: Signal Coral `#f87171`

## Evidence on Hand

- Live codebase across `clients/web/src/`, `desktop/`, `relay/`, and `src/pixel/`.
- Eval suites under `evals/suites/` and `evals/reports/`.

## Product Principles

1. **Operate with precision:** Chat, approvals, jobs, and voice states must stay legible at 320px–1440px without decorative clutter.
2. **Fail safe, never silent:** Disconnected hosts, pending approvals, tool progress, and errors surface explicit status and recovery controls (Cancel/Stop, Clear, Retry).
3. **Keep surfaces decoupled:** Desktop chat, Phone relay, and Voice Overlay share the core agent cleanly without cross-contaminating mic/wake-word or session state.
4. **Local ownership:** Files, memory, and code execution stay on the owner's laptop; the relay only bridges encrypted/authenticated jobs.

## Accessibility & Inclusion

- Mobile-first `16px` input sizing (prevents iOS zoom), `100dvh` viewport, `touch-action: manipulation`, keyboard Enter/Shift+Enter support, and `overflow-wrap: anywhere` for long tokens/URLs.
