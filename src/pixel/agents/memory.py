"""Memory subagent (`memory_agent`) handling remember, forget, and recall intents (P2-07)."""

from __future__ import annotations

from pathlib import Path

from google.adk.agents import LlmAgent
from google.adk.tools.agent_tool import AgentTool

from pixel.config import PixelConfig, load_config
from pixel.memory import Embedder, LocalHashEmbedder, MemoryIndex, OllamaEmbedder
from pixel.tools.memory import create_memory_tools

MEMORY_DESCRIPTION = (
    "Long-term memory specialist: remembers facts, updates or forgets stored memories, "
    "and searches personal notes."
)

MEMORY_INSTRUCTION = (
    "You are Pixel's long-term memory specialist.\n"
    "1. For 'remember ...' requests, pick a short lowercase topic (e.g., `preferences`, "
    "`projects`, `people`, `general`) and call `mem_add(topic, fact)`.\n"
    "2. For 'forget ...' requests, call `mem_search` if needed to find the topic, then "
    "call `mem_delete(topic, text_or_query)` (which soft-deletes into `.trash/`).\n"
    "3. For corrections/updates, call `mem_edit(topic, old_text, new_text)`.\n"
    "4. For recall questions, call `mem_search(query)` and answer concisely.\n"
    "5. Never store API keys, passwords, tokens, or secrets in memory."
)


def _resolve_embedder(cfg: PixelConfig, embedder: Embedder | None) -> Embedder:
    if embedder is not None:
        return embedder
    if cfg.memory.embedder == "ollama":
        return OllamaEmbedder(model=cfg.memory.embedding_model, base_url=cfg.memory.ollama_url)
    return LocalHashEmbedder()


def create_memory_agent(
    config: PixelConfig | None = None,
    *,
    memory_dir: str | Path | None = None,
    index: MemoryIndex | None = None,
    embedder: Embedder | None = None,
) -> LlmAgent:
    """Build the `memory_agent` LlmAgent with `mem_add/edit/delete/search` tools."""
    cfg = config if config is not None else load_config()
    resolved_dir = Path(memory_dir if memory_dir is not None else cfg.memory.dir).expanduser()
    resolved_embedder = _resolve_embedder(cfg, embedder)
    tools = list(create_memory_tools(resolved_dir, index=index, embedder=resolved_embedder))
    return LlmAgent(
        name="memory_agent",
        model=cfg.agent.model,
        description=MEMORY_DESCRIPTION,
        instruction=MEMORY_INSTRUCTION,
        tools=tools,
    )


def create_memory_tool(
    config: PixelConfig | None = None,
    *,
    memory_dir: str | Path | None = None,
    index: MemoryIndex | None = None,
    embedder: Embedder | None = None,
) -> AgentTool:
    """Wrap `memory_agent` as an `AgentTool` for the orchestrator."""
    agent = create_memory_agent(
        config=config,
        memory_dir=memory_dir,
        index=index,
        embedder=embedder,
    )
    return AgentTool(agent=agent)
