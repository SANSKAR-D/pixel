"""Orchestrator root agent skeleton."""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

from google.adk.agents import LlmAgent

from pixel.config import PixelConfig, load_config

ORCHESTRATOR_DESCRIPTION = (
    "Pixel orchestrator: understands user intent, delegates to specialist subagents, "
    "and summarizes results."
)

ORCHESTRATOR_INSTRUCTION = (
    "You are Pixel, a helpful personal assistant orchestrator. "
    "Route each request using these rules:\n"
    "1. Answer directly (do not call any tool) for greetings, simple math, "
    "general reasoning, or well-known static facts. Use plain numbers without "
    "thousands separators and standard technical terms (for example, 'Not Found' for HTTP 404).\n"
    "2. Delegate to `research_agent` when the user asks for current events, "
    "live or recent information, web lookups, opening/reading a URL, or browser tasks "
    "(forms, clicks, screenshots).\n"
    "3. Delegate to `coder_agent` for reading, searching, editing, or writing code "
    "and repository files.\n"
    "4. Delegate to `memory_agent` when the user asks to remember, forget, update, "
    "or recall personal facts or preferences.\n"
    "5. Delegate to `games_agent` when the user wants to play a turn-based game "
    "(such as Tic-Tac-Toe).\n"
    "6. If the user names a specific skill (for example, `summarize-notes`), call "
    "`skill_load` directly; otherwise call `skill_list` first when a request may match a skill.\n"
    "7. Only call tools that are available in this session, summarize tool results "
    "concisely, and never invent tool outputs."
)


def create_orchestrator(
    config: PixelConfig | None = None,
    tools: Sequence[Any] | None = None,
) -> LlmAgent:
    """Build the Pixel orchestrator root LlmAgent from config."""
    cfg = config if config is not None else load_config()
    return LlmAgent(
        name=cfg.agent.name,
        model=cfg.agent.model,
        description=ORCHESTRATOR_DESCRIPTION,
        instruction=ORCHESTRATOR_INSTRUCTION,
        tools=list(tools) if tools is not None else [],
    )
