"""Tests for ApprovalManager, reply parser, Gateway HITL, and T2 tools (P2-08..P2-10)."""

from __future__ import annotations

import asyncio
import json
import tempfile
import unittest
from collections.abc import AsyncGenerator
from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient
from google.adk.models.base_llm import BaseLlm
from google.adk.models.llm_request import LlmRequest
from google.adk.models.llm_response import LlmResponse
from google.adk.runners import Runner
from google.adk.sessions import InMemorySessionService
from google.genai import types

from pixel.agents.orchestrator import create_orchestrator
from pixel.config import AgentConfig, PixelConfig
from pixel.gateway import create_app
from pixel.hitl import ApprovalManager, parse_approval_reply
from pixel.policy import get_tool_tier, make_t2_before_tool_callback
from pixel.tools import create_t2_tools


class _StubT2Llm(BaseLlm):
    model: str = "stub-t2-llm"

    def __init__(self, tool_name: str, tool_args: dict[str, Any]) -> None:
        super().__init__()
        self._tool_name = tool_name
        self._tool_args = tool_args

    async def generate_content_async(
        self, llm_request: LlmRequest, stream: bool = False
    ) -> AsyncGenerator[LlmResponse]:
        del stream
        tool_responses = [
            p.function_response
            for c in llm_request.contents
            for p in (c.parts or [])
            if p.function_response is not None
        ]
        if not tool_responses:
            yield LlmResponse(
                content=types.Content(
                    role="model",
                    parts=[
                        types.Part.from_function_call(name=self._tool_name, args=self._tool_args)
                    ],
                )
            )
            return

        resp = tool_responses[-1].response or {}
        yield LlmResponse(
            content=types.Content(role="model", parts=[types.Part(text=json.dumps(resp))])
        )


class HitlApprovalTests(unittest.TestCase):
    def test_parse_approval_reply_variants(self) -> None:
        self.assertEqual(parse_approval_reply("approve").action, "approve")
        self.assertEqual(parse_approval_reply("deny").action, "deny")

        edited = parse_approval_reply("edit: command=echo safe", base_args={"command": "rm -rf"})
        self.assertEqual(edited.action, "edit")
        self.assertEqual(edited.edited_args, {"command": "echo safe"})

        with self.assertRaises(ValueError):
            parse_approval_reply("edit: ")

    def test_approval_manager_timeout_deny_and_audit_log(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            audit_path = Path(tmp) / "audit.jsonl"
            mgr = ApprovalManager(default_timeout=0.05, audit_log_path=audit_path)

            async def _run() -> None:
                timed_out = await mgr.request_approval("shell_exec", {"command": "echo 1"})
                self.assertEqual(timed_out.action, "deny")
                self.assertFalse(timed_out.approved)

                def _approve_soon(req: Any) -> None:
                    mgr.submit_response(req.request_id, "approve")

                mgr._prompt_callback = _approve_soon
                approved = await mgr.request_approval("git_push", {"repo": "."})
                self.assertTrue(approved.approved)

            asyncio.run(_run())
            lines = audit_path.read_text(encoding="utf-8").splitlines()
            self.assertEqual(len(lines), 2)
            self.assertEqual(json.loads(lines[0])["action"], "deny")
            self.assertEqual(json.loads(lines[1])["action"], "approve")

    def test_gateway_ws_approval_response_and_ui(self) -> None:
        mgr = ApprovalManager(default_timeout=2.0)
        cfg = PixelConfig(agent=AgentConfig(name="orchestrator", model="stub"))
        agent = create_orchestrator(config=cfg)
        agent.model = _StubT2Llm("shell_exec", {"command": "echo hi"})
        client = TestClient(create_app(config=cfg, agent=agent, approval_manager=mgr))

        index = client.get("/")
        body = index.text
        if "./assets/" in body:
            import re

            match = re.search(r'src="(\./assets/[^"]+\.js)"', body)
            self.assertIsNotNone(match)
            body = client.get(match.group(1).lstrip(".")).text
        self.assertIn("approval_response", body)
        self.assertIn("Deny", body)
        self.assertTrue("Allow" in body or "Approve" in body)

        with client.websocket_connect("/ws/session") as ws:
            ws.send_json({"type": "approval_response", "request_id": "missing", "reply": "approve"})
            ack = ws.receive_json()
            self.assertEqual(ack, {"type": "approval_ack", "request_id": "missing", "ok": False})

    def test_t2_tools_wrapped_with_approval_and_edit(self) -> None:
        for name in ("shell_exec", "fs_delete", "git_push"):
            self.assertEqual(get_tool_tier(name), "T2")

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            victim = root / "victim.txt"
            victim.write_text("keep", encoding="utf-8")
            shell_fn, delete_fn, push_fn = create_t2_tools(allowed_roots=[root])

            # 1. Timeout / deny blocks fs_delete so file stays intact.
            deny_mgr = ApprovalManager(default_timeout=0.02)
            cfg = PixelConfig(agent=AgentConfig(name="ops", model="stub"))
            agent = create_orchestrator(config=cfg, tools=[shell_fn, delete_fn, push_fn])
            agent.model = _StubT2Llm("fs_delete", {"path": str(victim)})
            agent.before_tool_callback = make_t2_before_tool_callback(approval_manager=deny_mgr)

            async def _run_agent(target: Any, sid: str) -> dict[str, Any]:
                runner = Runner(
                    app_name="pixel",
                    agent=target,
                    session_service=InMemorySessionService(),
                    auto_create_session=True,
                )
                out = ""
                msg = types.Content(role="user", parts=[types.Part(text="run")])
                async for ev in runner.run_async(user_id="u1", session_id=sid, new_message=msg):
                    if ev.content and ev.content.parts:
                        for p in ev.content.parts:
                            if p.text:
                                out = p.text
                return json.loads(out)

            denied_res = asyncio.run(_run_agent(agent, "s-deny"))
            self.assertFalse(denied_res["ok"])
            self.assertTrue(denied_res["requires_approval"])
            self.assertTrue(victim.exists())

            # 2. `edit:` reply rewrites shell_exec args before execution.
            edit_mgr = ApprovalManager(
                default_timeout=1.0,
                prompt_callback=lambda req: edit_mgr.submit_response(
                    req.request_id, "edit: command=echo edited-ok"
                ),
            )
            agent2 = create_orchestrator(config=cfg, tools=[shell_fn, delete_fn, push_fn])
            agent2.model = _StubT2Llm("shell_exec", {"command": "echo original", "cwd": str(root)})
            agent2.before_tool_callback = make_t2_before_tool_callback(approval_manager=edit_mgr)

            edited_res = asyncio.run(_run_agent(agent2, "s-edit"))
            self.assertTrue(edited_res["ok"])
            self.assertIn("edited-ok", edited_res["output"])


if __name__ == "__main__":
    unittest.main()
