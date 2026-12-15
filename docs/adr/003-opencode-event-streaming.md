# ADR-003: Use `opencode serve` HTTP + SSE API for Coding Event Streaming

- **Status:** Accepted
- **Date:** 2026-12-15

## Context

Pixel needs to run coding tasks via `opencode` (v1.19.6) inside git worktrees, stream progress to the user, support follow-up prompts and cancellation (`code_task_send`, `code_task_cancel`), and map `opencode` permission requests to Pixel's T2/HITL approval flow without ever passing permission-skipping flags (`--auto`).

We benchmarked both `opencode` interfaces on a toy git repository:
1. `opencode run --format json "<prompt>"`
2. `opencode serve --hostname 127.0.0.1 --port 0` with `OPENCODE_SERVER_PASSWORD` basic auth, `POST /session`, `POST /session/{id}/prompt_async`, and `GET /event` (SSE).

## Observed Behavior (OpenCode 1.19.6)

- **`opencode run --format json`**
  - Emits NDJSON events (`step_start`, `tool_use`, `text`, `step_finish` with `timestamp`, `sessionID`, `part`).
  - One-shot CLI invocation: no streaming text/part deltas, no `session.diff` or `session.status` events, no interactive permission-request/reply channel, and no HTTP endpoint for mid-run follow-up messages or clean abort beyond killing the OS process.
- **`opencode serve` + `/event` SSE**
  - Binds loopback (`127.0.0.1`) with Basic Auth (`OPENCODE_SERVER_PASSWORD`).
  - Streams complete real-time SSE events (`server.connected`, `session.created`, `session.updated`, `session.status`, `session.diff`, `message.updated`, `message.part.updated`, `session.idle`, and permission events).
  - Supports multi-turn sessions (`POST /session/{id}/prompt_async` returning `204`), cancellation, and explicit permission responses over HTTP.

## Decision

Use **`opencode serve` (loopback HTTP + `/event` SSE)** as the transport for `OpenCodeBackend` (P1-11).

## Alternatives Considered

- **`opencode run --format json` subprocess per turn:** Simpler to spawn for a single turn, but lacks complete streaming events (`message.part.updated`, `session.diff`, `session.status`), interactive permission handling, and clean mid-turn control.

## Consequences

- `OpenCodeBackend` will manage a loopback `opencode serve` process protected by a per-instance `OPENCODE_SERVER_PASSWORD`, parse SSE events from `GET /event`, and normalize them into `CodingEvent` records.
- Permission requests from `opencode` can be surfaced to Pixel's approval layer instead of using `--auto`.

## Revisit When

`opencode run --format json` adds full bidirectional permission/abort/delta support or `opencode serve` changes its HTTP/SSE contract in a breaking upgrade.
