# ADR-001: Use Google ADK as the Agent Framework

- **Status:** Accepted
- **Date:** 2026-12-13

## Context

Pixel needs a Python multi-agent runtime with a single root orchestrator, specialist subagents, built-in tool/model callbacks for policy enforcement, session management, MCP toolsets, and an evaluation harness.

## Decision

Use **Google Agent Development Kit (`google-adk`)** with Gemini via `google-genai` as Pixel's agent framework.

## Alternatives Considered

- **Custom async loop:** Full control, but requires re-implementing session state, tool schemas, MCP wiring, and eval runners.
- **LangGraph / other orchestration frameworks:** Viable, but `google-adk` aligns directly with Gemini (`google-genai`), provides `AgentTool` delegation and `before_*` / `after_*` callbacks out of the box, and includes `adk run` / `adk web` / ADK evals.

## Consequences

- Agent definitions, callbacks, and MCP integrations follow `google-adk` APIs (currently pinned via `uv.lock` at `2.16.1`).
- Coding execution remains behind Pixel's own `CodingBackend` interface (`opencode` by default) so ADK does not lock in the coding harness.

## Revisit When

`google-adk` blocks a required Pixel feature (e.g., streaming, callback control, or evaluation) or introduces breaking changes that outweigh its benefits.
