"""Research subagent backed by Tavily remote MCP wrapped as an AgentTool."""

from __future__ import annotations

from typing import TYPE_CHECKING

from google.adk.agents import LlmAgent
from google.adk.tools.agent_tool import AgentTool

from pixel.config import PixelConfig, load_config
from pixel.mcp.loader import load_mcp_toolset

if TYPE_CHECKING:
    from google.adk.tools.mcp_tool.mcp_toolset import McpToolset

RESEARCH_DESCRIPTION = "Web research specialist: searches the web for current facts and sources."

RESEARCH_INSTRUCTION = (
    "You are Pixel's web research specialist. Use the Tavily search tools to look up "
    "up-to-date information, verify facts, and return concise, accurate summaries with sources."
)


def create_tavily_toolset(config: PixelConfig | None = None) -> McpToolset:
    """Load the configured Tavily MCP toolset (falling back to default config)."""
    if config is not None and "tavily" in config.mcp:
        return load_mcp_toolset("tavily", config=config)
    return load_mcp_toolset("tavily")


def create_research_agent(config: PixelConfig | None = None) -> LlmAgent:
    """Build the research_agent LlmAgent using the configured model."""
    cfg = config if config is not None else load_config()
    return LlmAgent(
        name="research_agent",
        model=cfg.agent.model,
        description=RESEARCH_DESCRIPTION,
        instruction=RESEARCH_INSTRUCTION,
        tools=[create_tavily_toolset(config=cfg)],
    )


def create_research_tool(config: PixelConfig | None = None) -> AgentTool:
    """Wrap research_agent as an AgentTool for the orchestrator."""
    return AgentTool(agent=create_research_agent(config=config))
