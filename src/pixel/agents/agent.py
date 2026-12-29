"""ADK entrypoint exposing `root_agent`."""

import sys
from typing import Any

from google.adk.tools import FunctionTool

from pixel.agents.coder import create_coder_tool
from pixel.agents.games import create_games_tool
from pixel.agents.memory import create_memory_tool
from pixel.agents.orchestrator import create_orchestrator
from pixel.agents.research import create_research_tool
from pixel.config import load_config
from pixel.policy import (
    make_guardrail_before_model_callback,
    make_secret_scrubber_after_model_callback,
)
from pixel.tools import create_skill_tools


def _cli_t2_approval(tool_name: str, args: dict[str, Any]) -> bool:
    """Prompt on TTY stdin for T2 actions; default-deny when non-interactive."""
    if not sys.stdin.isatty():
        return False
    reply = input(f"\n[T2 approval required] {tool_name}({args}) — approve? [y/N]: ")
    return reply.strip().lower() in ("y", "yes")


_config = load_config()
root_agent = create_orchestrator(
    config=_config,
    tools=[
        create_research_tool(config=_config, approval_handler=_cli_t2_approval),
        create_coder_tool(config=_config, approval_handler=_cli_t2_approval),
        create_memory_tool(config=_config),
        create_games_tool(config=_config),
        *[FunctionTool(t) for t in create_skill_tools(_config.paths.skills_dirs)],
    ],
)
root_agent.before_model_callback = make_guardrail_before_model_callback()
root_agent.after_model_callback = make_secret_scrubber_after_model_callback()
