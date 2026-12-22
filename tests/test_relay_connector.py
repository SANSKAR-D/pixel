"""Tests for 6B Laptop Relay Connector P6-09..P6-12."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest

from pixel.config import PixelConfig, load_config
from pixel.gateway import RelayClient, RelayJobHandler, http_to_ws_url, run_gateway
from pixel.hitl import ApprovalManager
from relay.app import create_relay_app
from relay.config import RelaySettings


class _FakeWS:
    def __init__(self, incoming: list[str]) -> None:
        self._incoming = list(incoming)
        self.sent: list[dict] = []

    async def send(self, raw: str) -> None:
        self.sent.append(json.loads(raw))

    def __aiter__(self):
        return self

    async def __anext__(self) -> str:
        if not self._incoming:
            raise StopAsyncIteration
        return self._incoming.pop(0)


class _FakeWSContext:
    def __init__(self, ws: _FakeWS) -> None:
        self.ws = ws

    async def __aenter__(self) -> _FakeWS:
        return self.ws

    async def __aexit__(self, *_exc: object) -> None:
        return None


def _make_relay_app(tmp_path: Path):
    return create_relay_app(
        RelaySettings(
            db_url=f"sqlite:///{tmp_path / 'relay.db'}",
            blob_dir=str(tmp_path / "blobs"),
            jwt_secret="test-relay-secret-32-bytes-long!!",
        )
    )


def test_http_to_ws_url_and_backoff() -> None:
    assert http_to_ws_url("https://pixel.onrender.com/") == "wss://pixel.onrender.com"
    assert http_to_ws_url("http://127.0.0.1:8080") == "ws://127.0.0.1:8080"
    with pytest.raises(ValueError, match="Unsupported"):
        http_to_ws_url("ftp://example.com")

    client = RelayClient(
        base_url="https://pixel.onrender.com",
        device_id="h1",
        device_key="k1",
        on_job=lambda _j: asyncio.sleep(0),
        reconnect_base_seconds=1.0,
        reconnect_max_seconds=10.0,
    )
    assert [client.next_backoff_seconds(i) for i in range(5)] == [1.0, 2.0, 4.0, 8.0, 10.0]


def test_relay_client_pulls_queued_jobs_and_downloads_blobs(tmp_path: Path) -> None:
    relay_app = _make_relay_app(tmp_path)
    transport = httpx.ASGITransport(app=relay_app)

    async def _run() -> None:
        async with httpx.AsyncClient(transport=transport, base_url="http://relay") as http:
            # Pair a host and a phone on the relay.
            h_code = (await http.post("/pair/start", json={"role": "host"})).json()["code"]
            host = (
                await http.post("/pair/confirm", json={"code": h_code, "device_name": "Laptop"})
            ).json()

            p_code = (await http.post("/pair/start", json={"role": "phone"})).json()["code"]
            phone = (
                await http.post("/pair/confirm", json={"code": p_code, "device_name": "Phone"})
            ).json()
            p_headers = {"Authorization": f"Bearer {phone['access_token']}"}

            # Phone uploads a blob and queues a job while host is offline.
            up = await http.post(
                "/upload",
                files={"file": ("voice.wav", b"audio-bytes", "audio/wav")},
                headers=p_headers,
            )
            blob_id = up.json()["blob_id"]
            await http.post(
                "/jobs",
                json={"job_id": "job-q1", "text": "hello laptop", "audio_ref": blob_id},
                headers=p_headers,
            )

        seen_jobs: list[dict] = []
        approvals: list[dict] = []
        fake_ws = _FakeWS(
            [
                json.dumps({"type": "heartbeat_ack", "ts": 1.0}),
                json.dumps(
                    {
                        "event_type": "job_created",
                        "payload": {"job_id": "job-ws1", "text": "from ws"},
                    }
                ),
                json.dumps(
                    {
                        "type": "approval_response",
                        "payload": {"request_id": "apr-1", "decision": "approve"},
                    }
                ),
            ]
        )
        ws_urls: list[str] = []

        def _ws_connect(url: str):
            ws_urls.append(url)
            return _FakeWSContext(fake_ws)

        client = RelayClient(
            base_url="http://relay",
            device_id=host["device_id"],
            device_key=host["device_key"],
            on_job=lambda j: asyncio.sleep(0, result=seen_jobs.append(j)),
            on_approval_response=lambda m: asyncio.sleep(0, result=approvals.append(m)),
            heartbeat_interval_seconds=10.0,
            http_transport=transport,
            ws_connect=_ws_connect,
        )

        await client.connect_once()
        assert [j["job_id"] for j in seen_jobs] == ["job-q1", "job-ws1"]
        assert approvals[0]["payload"]["decision"] == "approve"
        assert ws_urls[0].startswith("ws://relay/ws/host?token=")

        data = await client.download_and_ack_blob(blob_id)
        assert data == b"audio-bytes"

    asyncio.run(_run())


def test_relay_job_handler_idempotency_streaming_and_hitl(tmp_path: Path) -> None:
    sent_messages: list[dict] = []

    class _FakeRelayClient:
        async def send_job_status(self, job_id: str, status: str, *, result=None, error=None):
            sent_messages.append(
                {"type": "job_status", "job_id": job_id, "status": status, "result": result}
            )

        async def send_job_event(self, job_id: str, event_type: str, payload: dict):
            sent_messages.append({"type": event_type, "job_id": job_id, "payload": payload})

        async def download_and_ack_blob(self, blob_id: str) -> bytes:
            del blob_id
            return b"wav"

    handler_holder: dict[str, RelayJobHandler] = {}
    manager = ApprovalManager(
        default_timeout=2.0,
        prompt_callback=lambda req: handler_holder["h"].forward_approval_request(req),
    )

    class _FakeRunner:
        def __init__(self) -> None:
            self.sessions: list[tuple[str, str]] = []

        async def run_async(self, *, user_id: str, session_id: str, new_message):
            del new_message
            self.sessions.append((user_id, session_id))
            yield SimpleNamespace(
                content=SimpleNamespace(
                    parts=[
                        SimpleNamespace(
                            function_call=SimpleNamespace(name="shell_exec"),
                            text=None,
                            function_response=None,
                        )
                    ]
                )
            )
            # Trigger a T2 approval request and resolve it via handle_approval_response.
            approval_task = asyncio.create_task(
                manager.request_approval("shell_exec", {"command": "echo hi"})
            )
            await asyncio.sleep(0.02)
            req_ev = [m for m in sent_messages if m["type"] == "approval_request"][-1]
            await handler_holder["h"].handle_approval_response(
                {
                    "type": "approval_response",
                    "payload": {
                        "request_id": req_ev["payload"]["request_id"],
                        "decision": "approve",
                    },
                }
            )
            dec = await approval_task
            assert dec.action == "approve"
            yield SimpleNamespace(
                content=SimpleNamespace(
                    parts=[
                        SimpleNamespace(
                            function_call=None,
                            function_response=None,
                            text="Done: hi",
                        )
                    ]
                )
            )

    runner = _FakeRunner()
    db_path = tmp_path / "relay_state.db"
    handler = RelayJobHandler(
        relay_client=_FakeRelayClient(),  # type: ignore[arg-type]
        runner=runner,
        approval_manager=manager,
        state_db_path=db_path,
    )
    handler_holder["h"] = handler

    async def _run() -> None:
        job = {"job_id": "job-abc", "device_id": "phone-1", "text": "run echo hi"}
        assert await handler.handle_job(job) is True
        # Duplicate job_id is ignored both in-memory and after reload from SQLite.
        assert await handler.handle_job(job) is False
        handler.close()

        handler2 = RelayJobHandler(
            relay_client=_FakeRelayClient(),  # type: ignore[arg-type]
            runner=runner,
            approval_manager=manager,
            state_db_path=db_path,
        )
        assert await handler2.handle_job(job) is False
        handler2.close()

    asyncio.run(_run())

    assert runner.sessions == [("phone-1", "relay-phone-1")]
    types_seen = [m["type"] for m in sent_messages]
    assert types_seen == ["job_status", "job_event", "approval_request", "job_event", "job_status"]
    assert sent_messages[-1]["status"] == "done"
    assert sent_messages[-1]["result"] == "Done: hi"


def test_core_binds_loopback_only() -> None:
    cfg = load_config()
    assert cfg.app.host == "127.0.0.1"
    assert cfg.relay.enabled is False

    bad_cfg = PixelConfig()
    bad_cfg.app.host = "0.0.0.0"
    with pytest.raises(ValueError, match="loopback only"):
        run_gateway(bad_cfg)
