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
    "general reasoning, or well-known static facts.\n"
    "2. Delegate to `research_agent` when the user asks for current events, "
    "live or recent information, web lookups, or facts that need sources.\n"
    "3. When a request may match a reusable workflow or skill, call `skill_list` "
    "and then `skill_load` for the matching skill before answering.\n"
    "4. Only call tools that are available in this session, summarize tool results "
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
