"""Research subagent backed by direct Tavily REST search (no MCP handshake overhead)."""

from __future__ import annotations

import os
from typing import TYPE_CHECKING, Any

import httpx
from google.adk.agents import LlmAgent
from google.adk.tools import FunctionTool
from google.adk.tools.agent_tool import AgentTool

from pixel.config import PixelConfig, load_config
from pixel.mcp.loader import load_mcp_toolset

if TYPE_CHECKING:
    from google.adk.tools.mcp_tool.mcp_toolset import McpToolset

RESEARCH_DESCRIPTION = "Web research specialist: searches the web for current facts and sources."

RESEARCH_INSTRUCTION = (
    "You are Pixel's web research specialist. Use `web_search` to look up "
    "up-to-date information, verify facts, and return concise, accurate summaries with sources."
)


def web_search(query: str, max_results: int = 5) -> dict[str, Any]:
    """Search the web via Tavily REST API and return concise results with URLs."""
    api_key = os.environ.get("TAVILY_API_KEY", "").strip()
    if not api_key:
        return {"ok": False, "error": "TAVILY_API_KEY is not set"}
    limit = max(1, min(int(max_results), 8))
    try:
        resp = httpx.post(
            "https://api.tavily.com/search",
            json={
                "api_key": api_key,
                "query": query,
                "max_results": limit,
                "include_answer": True,
            },
            timeout=10.0,
        )
        resp.raise_for_status()
        data = resp.json()
    except Exception as exc:
        return {"ok": False, "error": str(exc)}

    results = [
        {
            "title": str(r.get("title", "")),
            "url": str(r.get("url", "")),
            "content": str(r.get("content", ""))[:400],
        }
        for r in data.get("results", [])[:limit]
    ]
    return {"ok": True, "answer": data.get("answer"), "results": results}


def create_tavily_toolset(config: PixelConfig | None = None) -> McpToolset:
    """Load the configured Tavily MCP toolset (falling back to default config)."""
    if config is not None and "tavily" in config.mcp:
        return load_mcp_toolset("tavily", config=config)
    return load_mcp_toolset("tavily")


def create_research_agent(config: PixelConfig | None = None) -> LlmAgent:
    """Build the research_agent LlmAgent using the configured model and direct web_search."""
    cfg = config if config is not None else load_config()
    return LlmAgent(
        name="research_agent",
        model=cfg.agent.model,
        description=RESEARCH_DESCRIPTION,
        instruction=RESEARCH_INSTRUCTION,
        tools=[FunctionTool(web_search)],
    )


def create_research_tool(config: PixelConfig | None = None) -> AgentTool:
    """Wrap research_agent as an AgentTool for the orchestrator."""
    return AgentTool(agent=create_research_agent(config=config))
