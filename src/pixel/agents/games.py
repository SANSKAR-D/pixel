"""Games subagent (`games_agent`) for turn-based games such as Tic-Tac-Toe (P8-01)."""

from __future__ import annotations

from google.adk.agents import LlmAgent
from google.adk.tools import AgentTool, FunctionTool

from pixel.config import PixelConfig, load_config
from pixel.tools.games import create_game_tools

GAMES_DESCRIPTION = (
    "Turn-based games specialist: plays Tic Tac Toe, Connect Four, and Rock Paper Scissors."
)

GAMES_INSTRUCTION = (
    "You are Pixel's games agent. Use `game_start` (`tic_tac_toe`, `connect_four`, or `rps`), "
    "`game_play_turn` to apply the user's move and play your own reply, "
    "or `game_state` / `game_legal_moves` / `game_step` to inspect or advance the board. "
    "Always show the board clearly and list available legal moves when it is the user's turn."
)


def create_games_agent(config: PixelConfig | None = None) -> LlmAgent:
    """Build the `games_agent` LlmAgent with turn-based game tools."""
    cfg = config if config is not None else load_config()
    tools = [FunctionTool(t) for t in create_game_tools()]
    return LlmAgent(
        name="games_agent",
        model=cfg.agent.model,
        description=GAMES_DESCRIPTION,
        instruction=GAMES_INSTRUCTION,
        tools=tools,
    )


def create_games_tool(config: PixelConfig | None = None) -> AgentTool:
    """Wrap `games_agent` as an `AgentTool` for the orchestrator."""
    return AgentTool(agent=create_games_agent(config=config))
