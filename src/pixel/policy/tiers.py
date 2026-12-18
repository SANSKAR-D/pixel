"""Config-driven risk tier registry, per-agent allowlists, and T2 approval guard (P3-01, P3-02)."""

from __future__ import annotations

import inspect
from collections.abc import Awaitable, Callable
from typing import Any

from google.adk.tools.base_tool import BaseTool
from google.adk.tools.tool_context import ToolContext

from pixel.config import DEFAULT_TOOL_TIERS, PixelConfig, RiskTier, load_config
from pixel.hitl import ApprovalDecision, ApprovalManager

ApprovalHandler = Callable[[str, dict[str, Any]], Awaitable[bool] | bool]
TOOL_RISK_TIERS: dict[str, RiskTier] = DEFAULT_TOOL_TIERS


def get_tool_tier(tool_name: str, *, config: PixelConfig | None = None) -> RiskTier:
    """Return the configured risk tier for `tool_name` (defaults to T1)."""
    cfg = config if config is not None else load_config()
    return cfg.policy.tiers.get(tool_name, "T1")


def is_tool_allowed(
    agent_name: str | None,
    tool_name: str,
    *,
    config: PixelConfig | None = None,
) -> bool:
    """Return True if `agent_name` is permitted to invoke `tool_name`."""
    if not agent_name:
        return True
    cfg = config if config is not None else load_config()
    allowlist = cfg.policy.agent_allowlists.get(agent_name)
    if allowlist is None:
        return True
    return tool_name in allowlist


def make_t2_before_tool_callback(
    approval_handler: ApprovalHandler | None = None,
    *,
    approval_manager: ApprovalManager | None = None,
    config: PixelConfig | None = None,
) -> Callable[[BaseTool, dict[str, Any], ToolContext], Awaitable[dict[str, Any] | None]]:
    """Return an ADK `before_tool_callback` enforcing per-agent allowlists and T2 approval."""
    cfg = config if config is not None else load_config()

    async def _before_tool(
        tool: BaseTool,
        args: dict[str, Any],
        tool_context: ToolContext,
    ) -> dict[str, Any] | None:
        agent_name = getattr(tool_context, "agent_name", None)
        if not is_tool_allowed(agent_name, tool.name, config=cfg):
            return {
                "ok": False,
                "blocked_by": "allowlist",
                "error": f"Tool '{tool.name}' is not in allowlist for agent '{agent_name}'.",
            }

        tier = get_tool_tier(tool.name, config=cfg)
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


make_policy_before_tool_callback = make_t2_before_tool_callback
