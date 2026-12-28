# ADR-006: Use Local Playwright MCP Instead of Tinyfish MCP for Web Tasks

- **Date:** 2026-12-28
- **Status:** Accepted

## Context
Phase 7 task `P7-01` originally planned to wire Tinyfish MCP into `research_agent` with timeouts and cost caps. Tinyfish's free Hobby tier covers search and fetch, while multi-step browser automation (`TinyAgent` / `TinyBrowser`) is paid pay-as-you-go.

## Decision
Use local `@playwright/mcp` over `stdio` (`playwright-mcp --user-data-dir=~/.pixel/playwright-profile`) alongside the existing direct `web_search` tool in `research_agent`:
- **Cost:** `$0` (`max_cost_usd: 0.0`) with no external browser-automation API key or billing account.
- **Visibility & dedicated profile:** Runs headed (visible window) with a dedicated persistent profile at `~/.pixel/playwright-profile` (separate from the user's main browser), allowing optional sign-in for forms while keeping arbitrary JS execution (`browser_evaluate`) and file uploads excluded via `tool_filter`.
- **Caps & T2 approval:** Enforces a `30.0s` MCP timeout, `max_calls_per_turn: 12` per invocation, and **T2 approval** on interactive browser actions (`browser_click`, `browser_type`, `browser_fill_form`, `browser_press_key`, `browser_select_option`).

## Consequences
- Requires `npm install -g @playwright/mcp` and `npx playwright install chromium` on the host for live browser runs.
- Web search continues to use `web_search` (Tavily free tier) since `@playwright/mcp` does not provide search.
