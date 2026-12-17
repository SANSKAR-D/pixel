"""Risk tier registry and T2 approval guard for ADK tool callbacks."""

from __future__ import annotations

import inspect
from collections.abc import Awaitable, Callable
from typing import Any, Literal

from google.adk.tools.base_tool import BaseTool
from google.adk.tools.tool_context import ToolContext

from pixel.hitl import ApprovalDecision, ApprovalManager

RiskTier = Literal["T0", "T1", "T2"]
ApprovalHandler = Callable[[str, dict[str, Any]], Awaitable[bool] | bool]

TOOL_RISK_TIERS: dict[str, RiskTier] = {
    "code_task_status": "T0",
    "code_task_diff": "T0",
    "fs_read": "T0",
    "fs_search": "T0",
    "mem_search": "T0",
    "skill_list": "T0",
    "skill_load": "T0",
    "code_task_start": "T1",
    "code_task_send": "T1",
    "code_task_revert": "T1",
    "code_task_cancel": "T1",
    "fs_patch": "T1",
    "mem_add": "T1",
    "mem_edit": "T1",
    "mem_delete": "T1",
    "code_task_apply": "T2",
    "shell_exec": "T2",
    "fs_delete": "T2",
    "git_push": "T2",
}


def get_tool_tier(tool_name: str) -> RiskTier:
    """Return the configured risk tier for `tool_name` (defaults to T1)."""
    return TOOL_RISK_TIERS.get(tool_name, "T1")


def make_t2_before_tool_callback(
    approval_handler: ApprovalHandler | None = None,
    *,
    approval_manager: ApprovalManager | None = None,
) -> Callable[[BaseTool, dict[str, Any], ToolContext], Awaitable[dict[str, Any] | None]]:
    """Return an ADK `before_tool_callback` that blocks T2 tools without approval."""

    async def _before_tool(
        tool: BaseTool,
        args: dict[str, Any],
        tool_context: ToolContext,
    ) -> dict[str, Any] | None:
        del tool_context
        tier = get_tool_tier(tool.name)
        if tier != "T2":
            return None

        if approval_manager is not None:
            decision: ApprovalDecision = await approval_manager.request_approval(
                tool.name, args, tier=tier
            )
            if decision.action == "edit" and decision.edited_args is not None:
                args.clear()
                args.update(decision.edited_args)
                return None
            if decision.approved:
                return None
            return {
                "ok": False,
                "tier": "T2",
                "requires_approval": True,
                "error": decision.reason or f"T2 action '{tool.name}' was denied.",
            }

        if approval_handler is None:
            return {
                "ok": False,
                "tier": "T2",
                "requires_approval": True,
                "error": f"T2 action '{tool.name}' requires explicit human approval.",
            }

        try:
            res = approval_handler(tool.name, args)
            approved = bool(await res) if inspect.isawaitable(res) else bool(res)
        except Exception as exc:
            return {
                "ok": False,
                "tier": "T2",
                "requires_approval": True,
                "error": f"Approval check failed for '{tool.name}': {exc}",
            }

        if not approved:
            return {
                "ok": False,
                "tier": "T2",
                "requires_approval": True,
                "error": f"T2 action '{tool.name}' was denied.",
            }
        return None

    return _before_tool
