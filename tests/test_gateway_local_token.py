"""Tests for Gateway /health and PIXEL_LOCAL_TOKEN enforcement (P6-14)."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from pixel.gateway.app import create_app


def test_gateway_health_and_local_token_auth(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("PIXEL_LOCAL_TOKEN", "secret-launch-token")
    app = create_app()
    with TestClient(app) as client:
        assert client.get("/health").json()["status"] == "ok"

        with pytest.raises(WebSocketDisconnect) as exc_info:
            with client.websocket_connect("/ws/session"):
                pass
        assert exc_info.value.code == 4001

        with pytest.raises(WebSocketDisconnect) as exc_info2:
            with client.websocket_connect("/ws/session?token=wrong"):
                pass
        assert exc_info2.value.code == 4001

        with client.websocket_connect("/ws/session?token=secret-launch-token") as ws:
            assert ws is not None
