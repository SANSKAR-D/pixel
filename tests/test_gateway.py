"""Tests for Gateway v0 (FastAPI WS /ws/session + minimal web UI, P1-16)."""

from __future__ import annotations

import unittest
from collections.abc import AsyncGenerator

from fastapi.testclient import TestClient
from google.adk.models.base_llm import BaseLlm
from google.adk.models.llm_request import LlmRequest
from google.adk.models.llm_response import LlmResponse
from google.genai import types

from pixel.agents.orchestrator import create_orchestrator
from pixel.config import AgentConfig, AppConfig, PixelConfig
from pixel.gateway import create_app, run_gateway


class _StubGatewayLlm(BaseLlm):
    model: str = "stub-gateway-llm"

    async def generate_content_async(
        self, llm_request: LlmRequest, stream: bool = False
    ) -> AsyncGenerator[LlmResponse]:
        del stream
        last_text = ""
        for content in reversed(llm_request.contents):
            if content.role == "user" and content.parts:
                last_text = "".join(p.text or "" for p in content.parts)
                break
        yield LlmResponse(
            content=types.Content(role="model", parts=[types.Part(text=f"Echo: {last_text}")])
        )


class GatewayTests(unittest.TestCase):
    def _make_client(self) -> TestClient:
        cfg = PixelConfig(agent=AgentConfig(name="orchestrator", model="stub-gateway-llm"))
        agent = create_orchestrator(config=cfg)
        agent.model = _StubGatewayLlm()
        return TestClient(create_app(config=cfg, agent=agent))

    def test_health_and_web_ui(self) -> None:
        client = self._make_client()
        health = client.get("/health")
        self.assertEqual(health.status_code, 200)
        self.assertEqual(health.json(), {"status": "ok", "app": "pixel"})

        index = client.get("/")
        self.assertEqual(index.status_code, 200)
        body = index.text
        if "./assets/" in body:
            import re

            match = re.search(r'src="(\./assets/[^"]+\.js)"', body)
            self.assertIsNotNone(match)
            body = client.get(match.group(1).lstrip(".")).text
        self.assertIn("/ws/session", body)

    def test_websocket_session_streams_text_and_validates_input(self) -> None:
        client = self._make_client()
        with client.websocket_connect("/ws/session") as ws:
            ws.send_text("not-json")
            self.assertEqual(ws.receive_json()["type"], "error")

            ws.send_json({"type": "message", "text": "   "})
            self.assertEqual(ws.receive_json()["type"], "error")

            ws.send_json({"type": "message", "text": "Hello Pixel", "session_id": "s-1"})
            frame1 = ws.receive_json()
            frame2 = ws.receive_json()
            self.assertEqual(frame1, {"type": "text", "text": "Echo: Hello Pixel"})
            self.assertEqual(frame2, {"type": "done", "session_id": "s-1"})

    def test_local_tictactoe_endpoints(self) -> None:
        client = self._make_client()
        s0 = client.get("/local/games/tictactoe")
        self.assertEqual(s0.status_code, 200)
        self.assertEqual(len(s0.json()["legal_moves"]), 9)

        mv = client.post("/local/games/tictactoe/move", json={"move": "4"})
        self.assertEqual(mv.status_code, 200)
        data = mv.json()
        self.assertTrue(data["ok"])
        self.assertEqual(data["board"][4], "X")
        self.assertIn("pixel_move", data)
        self.assertEqual(len(data["legal_moves"]), 7)

        rst = client.post("/local/games/tictactoe/reset")
        self.assertEqual(rst.status_code, 200)
        self.assertEqual(len(rst.json()["legal_moves"]), 9)

        c4 = client.post("/local/games/connect4/move", json={"move": "3"})
        self.assertEqual(c4.status_code, 200)
        self.assertTrue(c4.json()["ok"])

        rps = client.post("/local/games/rps/move", json={"move": "rock"})
        self.assertEqual(rps.status_code, 200)
        self.assertTrue(rps.json()["ok"])

        self.assertEqual(client.get("/local/games/unknown").status_code, 404)

    def test_run_gateway_rejects_non_loopback_host(self) -> None:
        cfg = PixelConfig(app=AppConfig(host="0.0.0.0"))
        with self.assertRaises(ValueError):
            run_gateway(config=cfg)


if __name__ == "__main__":
    unittest.main()
