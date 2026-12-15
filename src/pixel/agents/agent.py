"""ADK entrypoint exposing `root_agent`."""

from google.adk.tools import FunctionTool

from pixel.agents.orchestrator import create_orchestrator
from pixel.agents.research import create_research_tool
from pixel.config import load_config
from pixel.tools import create_skill_tools

_config = load_config()
root_agent = create_orchestrator(
    config=_config,
    tools=[
        create_research_tool(config=_config),
        *[FunctionTool(t) for t in create_skill_tools(_config.paths.skills_dirs)],
    ],
)
