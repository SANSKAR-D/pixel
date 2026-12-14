"""ADK entrypoint exposing `root_agent`."""

from pixel.agents.orchestrator import create_orchestrator
from pixel.agents.research import create_research_tool
from pixel.config import load_config

_config = load_config()
root_agent = create_orchestrator(config=_config, tools=[create_research_tool(config=_config)])
