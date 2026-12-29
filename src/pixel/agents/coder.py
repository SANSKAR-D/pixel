"""Coding subagent (`coder_agent`) delegating coding tasks through `CodingBackend`."""

from __future__ import annotations

from typing import Any

from google.adk.agents import LlmAgent
from google.adk.tools.agent_tool import AgentTool

from pixel.coding import CodingBackend, OpenCodeBackend
from pixel.config import PixelConfig, load_config
from pixel.hitl import ApprovalManager
from pixel.policy import ApprovalHandler, make_t2_before_tool_callback
from pixel.tools.coding import create_coding_tools
from pixel.tools.fs import create_fs_tools

CODER_DESCRIPTION = (
    "Software engineering specialist: delegates multi-file coding tasks to the isolated "
    "coding backend, inspects diffs, and makes small direct reads/patches."
)

CODER_INSTRUCTION = (
    "You are Pixel's coding specialist.\n"
    "1. For small direct reads or single-hunk edits, use `fs_read`, `fs_search`, and `fs_patch`.\n"
    "2. For non-trivial coding tasks, start an isolated task with `code_task_start`, monitor "
    "with `code_task_status`, send follow-ups with `code_task_send`, and inspect changes with "
    "`code_task_diff`.\n"
    "3. `fs_patch` and `code_task_apply` are T2 actions that show the diff and require human "
    "approval before writing; if denied or pending approval, do not retry without approval "
    "and inform the user.\n"
    "4. Use `code_task_revert` or `code_task_cancel` when discarding or stopping a task."
)


def create_coder_agent(
    config: PixelConfig | None = None,
    *,
    backend: CodingBackend | None = None,
    approval_handler: ApprovalHandler | None = None,
    approval_manager: ApprovalManager | None = None,
    include_fs_tools: bool = True,
) -> LlmAgent:
    """Build the `coder_agent` LlmAgent with `code_task_*` tools and T2 approval guard."""
    cfg = config if config is not None else load_config()
    resolved_backend = backend or OpenCodeBackend(
        use_worktrees=True,
        allowed_roots=cfg.paths.allowed_roots,
    )
    tools: list[Any] = list(
        create_coding_tools(resolved_backend, allowed_roots=cfg.paths.allowed_roots)
    )
    if include_fs_tools:
        tools.extend(create_fs_tools(allowed_roots=cfg.paths.allowed_roots))

    return LlmAgent(
        name="coder_agent",
        model=cfg.agent.model,
        description=CODER_DESCRIPTION,
        instruction=CODER_INSTRUCTION,
        tools=tools,
        before_tool_callback=make_t2_before_tool_callback(
            approval_handler,
            approval_manager=approval_manager,
        ),
    )


def create_coder_tool(
    config: PixelConfig | None = None,
    *,
    backend: CodingBackend | None = None,
    approval_handler: ApprovalHandler | None = None,
    approval_manager: ApprovalManager | None = None,
) -> AgentTool:
    """Wrap `coder_agent` as an `AgentTool` for the orchestrator."""
    agent = create_coder_agent(
        config=config,
        backend=backend,
        approval_handler=approval_handler,
        approval_manager=approval_manager,
    )
    return AgentTool(agent=agent)
