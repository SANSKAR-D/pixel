"""Human-in-the-loop ApprovalManager, reply parser, and JSONL audit log (P2-08, P2-09)."""

from __future__ import annotations

import asyncio
import inspect
import json
import secrets
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, Field


class ApprovalDecision(BaseModel):
    """Outcome of a human approval request."""

    action: Literal["approve", "deny", "edit"]
    edited_args: dict[str, Any] | None = None
    reason: str | None = None

    @property
    def approved(self) -> bool:
        return self.action in ("approve", "edit")


class ApprovalRequest(BaseModel):
    """Pending T2 approval request surfaced to UI/CLI."""

    request_id: str
    tool_name: str
    args: dict[str, Any] = Field(default_factory=dict)
    tier: str = "T2"
    created_at: datetime = Field(default_factory=lambda: datetime.now(UTC))


PromptCallback = Callable[[ApprovalRequest], Awaitable[None] | None]


def parse_approval_reply(
    text: str,
    *,
    base_args: dict[str, Any] | None = None,
) -> ApprovalDecision:
    """Parse `approve`, `deny`, or `edit: ...` human replies into `ApprovalDecision`."""
    raw = text.strip()
    lowered = raw.lower()
    if lowered in ("approve", "approved", "yes", "y", "ok"):
        return ApprovalDecision(action="approve")
    if lowered in ("deny", "denied", "no", "n", "reject"):
        return ApprovalDecision(action="deny", reason="Denied by user.")

    if lowered.startswith("edit:"):
        payload = raw[5:].strip()
        if not payload:
            raise ValueError("Empty edit: payload")
        merged = dict(base_args or {})
        if payload.startswith("{"):
            parsed = json.loads(payload)
            if not isinstance(parsed, dict):
                raise ValueError("edit: JSON payload must be an object")
            merged.update(parsed)
            return ApprovalDecision(action="edit", edited_args=merged)

        if "=" not in payload:
            raise ValueError("edit: payload must be JSON object or key=value")
        for chunk in payload.split(","):
            if "=" not in chunk:
                raise ValueError(f"Invalid edit assignment: {chunk!r}")
            key, val = chunk.split("=", 1)
            k = key.strip()
            if not k:
                raise ValueError("Empty key in edit: payload")
            merged[k] = val.strip()
        return ApprovalDecision(action="edit", edited_args=merged)

    raise ValueError(f"Unrecognized approval reply: {text!r}")


class ApprovalManager:
    """Manages async approval request/response lifecycles with timeout=deny and JSONL audit log."""

    def __init__(
        self,
        *,
        default_timeout: float = 30.0,
        audit_log_path: Path | str | None = None,
        prompt_callback: PromptCallback | None = None,
    ) -> None:
        self._default_timeout = default_timeout
        self._audit_log_path = Path(audit_log_path) if audit_log_path is not None else None
        self._prompt_callback = prompt_callback
        self._pending: dict[str, tuple[ApprovalRequest, asyncio.Future[ApprovalDecision]]] = {}

    def pending_requests(self) -> list[ApprovalRequest]:
        """Return currently pending approval requests."""
        return [req for req, _ in self._pending.values()]

    def _write_audit(self, req: ApprovalRequest, decision: ApprovalDecision) -> None:
        if self._audit_log_path is None:
            return
        self._audit_log_path.parent.mkdir(parents=True, exist_ok=True)
        record = {
            "timestamp": datetime.now(UTC).isoformat(),
            "request_id": req.request_id,
            "tool_name": req.tool_name,
            "args": req.args,
            "tier": req.tier,
            "action": decision.action,
            "edited_args": decision.edited_args,
            "reason": decision.reason,
        }
        with self._audit_log_path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(record) + "\n")

    async def request_approval(
        self,
        tool_name: str,
        args: dict[str, Any],
        *,
        tier: str = "T2",
        timeout: float | None = None,
    ) -> ApprovalDecision:
        """Emit an approval request and await a reply; default-deny on timeout or error."""
        req = ApprovalRequest(
            request_id=f"apr-{secrets.token_hex(4)}",
            tool_name=tool_name,
            args=dict(args),
            tier=tier,
        )
        loop = asyncio.get_running_loop()
        fut: asyncio.Future[ApprovalDecision] = loop.create_future()
        self._pending[req.request_id] = (req, fut)

        wait_s = self._default_timeout if timeout is None else timeout
        try:
            if self._prompt_callback is not None:
                res = self._prompt_callback(req)
                if inspect.isawaitable(res):
                    await res
            decision = await asyncio.wait_for(fut, timeout=wait_s)
        except TimeoutError:
            decision = ApprovalDecision(
                action="deny",
                reason=f"Approval timed out after {wait_s}s (default-deny).",
            )
        except Exception as exc:
            decision = ApprovalDecision(
                action="deny",
                reason=f"Approval flow error (default-deny): {exc}",
            )
        finally:
            self._pending.pop(req.request_id, None)

        self._write_audit(req, decision)
        return decision

    def submit_response(self, request_id: str, response: ApprovalDecision | str) -> bool:
        """Resolve a pending approval request with an `ApprovalDecision` or text reply."""
        entry = self._pending.get(request_id)
        if entry is None:
            return False
        req, fut = entry
        if fut.done():
            return False
        decision = (
            response
            if isinstance(response, ApprovalDecision)
            else parse_approval_reply(response, base_args=req.args)
        )
        fut.set_result(decision)
        return True
