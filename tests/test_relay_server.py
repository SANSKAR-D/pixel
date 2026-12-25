"""Tests for Pixel Relay Server P6-01..P6-06."""

from __future__ import annotations

import time
from pathlib import Path

from fastapi.testclient import TestClient

from relay.app import create_relay_app
from relay.config import RelaySettings


def _make_client(tmp_path: Path, **overrides) -> TestClient:
    settings = RelaySettings(
        db_url=f"sqlite:///{tmp_path / 'relay.db'}",
        blob_dir=str(tmp_path / "blobs"),
        jwt_secret="test-relay-secret-32-bytes-long!!",
        sweep_interval_seconds=60.0,
        **overrides,
    )
    app = create_relay_app(settings)
    return TestClient(app)


def _pair(client: TestClient, *, role: str, name: str) -> dict:
    start = client.post("/pair/start", json={"role": role})
    assert start.status_code == 200
    code = start.json()["code"]
    conf = client.post("/pair/confirm", json={"code": code, "device_name": name})
    assert conf.status_code == 200
    return conf.json()


def test_relay_health_pairing_jwt_and_revoke(tmp_path: Path) -> None:
    with _make_client(tmp_path) as client:
        assert client.get("/health").json() == {"ok": True, "hosts": 0, "phones": 0}
        assert client.get("/presence").status_code == 401

        start = client.post("/pair/start", json={"role": "phone"})
        code = start.json()["code"]
        phone = client.post("/pair/confirm", json={"code": code, "device_name": "Pixel Phone"})
        assert phone.status_code == 200
        pdata = phone.json()
        assert pdata["role"] == "phone"

        # One-time pairing code cannot be reused.
        reuse = client.post("/pair/confirm", json={"code": code, "device_name": "Other"})
        assert reuse.status_code == 400

        # Exchange device_key for a fresh JWT.
        tok = client.post(
            "/auth/token",
            json={"device_id": pdata["device_id"], "device_key": pdata["device_key"]},
        )
        assert tok.status_code == 200
        headers = {"Authorization": f"Bearer {tok.json()['access_token']}"}
        assert client.get("/presence", headers=headers).status_code == 200

        # Revoke device -> token is immediately rejected.
        rev = client.post(f"/devices/{pdata['device_id']}/revoke", headers=headers)
        assert rev.status_code == 200
        assert client.get("/presence", headers=headers).status_code == 401


def test_relay_job_state_machine_idempotency_and_ttl(tmp_path: Path) -> None:
    with _make_client(tmp_path) as client:
        phone = _pair(client, role="phone", name="Phone")
        headers = {"Authorization": f"Bearer {phone['access_token']}"}

        # Idempotent create with explicit job_id.
        j1 = client.post("/jobs", json={"job_id": "job-1", "text": "check inbox"}, headers=headers)
        j2 = client.post("/jobs", json={"job_id": "job-1", "text": "check inbox"}, headers=headers)
        assert j1.status_code == 200
        assert j1.json()["status"] == "queued"
        assert j2.json()["job_id"] == "job-1"

        # Valid transitions: queued -> running -> done.
        r_run = client.post("/jobs/job-1/status", json={"status": "running"}, headers=headers)
        assert r_run.json()["status"] == "running"
        r_done = client.post(
            "/jobs/job-1/status",
            json={"status": "done", "result": "2 unread"},
            headers=headers,
        )
        assert r_done.json()["status"] == "done"
        assert r_done.json()["result"] == "2 unread"

        # Invalid transition from terminal state returns 409.
        bad = client.post("/jobs/job-1/status", json={"status": "running"}, headers=headers)
        assert bad.status_code == 409

        # TTL sweeper marks expired jobs as expired.
        client.post(
            "/jobs",
            json={"job_id": "job-exp", "text": "old", "ttl_seconds": 1},
            headers=headers,
        )
        swept = client.app.state.relay_store.sweep_expired(now=time.time() + 10.0)
        assert swept["expired_jobs"] == 1
        assert client.get("/jobs/job-exp", headers=headers).json()["status"] == "expired"

        # Delete single job and clear pending queued/running jobs.
        client.post("/jobs", json={"job_id": "job-q-del", "text": "q"}, headers=headers)
        assert client.delete("/jobs", headers=headers).json()["deleted"] == 1
        assert client.get("/jobs/job-q-del", headers=headers).status_code == 404
        assert client.delete("/jobs/job-1", headers=headers).json()["deleted"] is True


def test_relay_websockets_presence_and_event_resume(tmp_path: Path) -> None:
    with _make_client(tmp_path) as client:
        phone = _pair(client, role="phone", name="Phone")
        host = _pair(client, role="host", name="Laptop")
        p_headers = {"Authorization": f"Bearer {phone['access_token']}"}

        # Phone queues a job while host is offline.
        queued = client.post(
            "/jobs",
            json={"job_id": "job-offline", "text": "summarize"},
            headers=p_headers,
        )
        assert queued.json()["status"] == "queued"
        assert client.get("/presence", headers=p_headers).json()["host_online"] is False

        # Host connects -> receives queued job automatically and marks host_online=True.
        with client.websocket_connect(f"/ws/host?token={host['access_token']}") as ws_host:
            pushed = ws_host.receive_json()
            assert pushed["event_type"] == "job_created"
            assert pushed["job_id"] == "job-offline"
            assert pushed["payload"]["status"] == "delivered"

            ws_host.send_json({"type": "heartbeat"})
            assert ws_host.receive_json()["type"] == "heartbeat_ack"
            assert client.get("/presence", headers=p_headers).json()["host_online"] is True

            ws_host.send_json({"type": "job_status", "job_id": "job-offline", "status": "running"})
            ws_host.send_json(
                {
                    "type": "job_event",
                    "job_id": "job-offline",
                    "payload": {"chunk": "Working on it..."},
                }
            )
            ws_host.send_json(
                {
                    "type": "job_status",
                    "job_id": "job-offline",
                    "status": "done",
                    "result": "Summary ready.",
                }
            )

        # Phone connects with last_event_id=0 and replays all missed events in order.
        with client.websocket_connect(
            f"/ws/phone?token={phone['access_token']}&last_event_id=0"
        ) as ws_phone:
            ev1 = ws_phone.receive_json()
            ev2 = ws_phone.receive_json()
            ev3 = ws_phone.receive_json()
            ev4 = ws_phone.receive_json()
            ev5 = ws_phone.receive_json()
            assert [e["event_type"] for e in (ev1, ev2, ev3, ev4, ev5)] == [
                "job_status",
                "job_status",
                "job_status",
                "job_event",
                "job_status",
            ]
            assert ev5["payload"]["status"] == "done"
            assert ev5["payload"]["result"] == "Summary ready."
            last_id = ev3["event_id"]

        # Reconnect resuming from last_id only receives events > last_id.
        with client.websocket_connect(
            f"/ws/phone?token={phone['access_token']}&last_event_id={last_id}"
        ) as ws_phone_resume:
            resumed_a = ws_phone_resume.receive_json()
            resumed_b = ws_phone_resume.receive_json()
            assert resumed_a["event_id"] == ev4["event_id"]
            assert resumed_b["event_id"] == ev5["event_id"]


def test_relay_blobs_upload_download_ack_and_ttl(tmp_path: Path) -> None:
    with _make_client(tmp_path, blob_ttl_seconds=2) as client:
        phone = _pair(client, role="phone", name="Phone")
        headers = {"Authorization": f"Bearer {phone['access_token']}"}

        up = client.post(
            "/upload",
            files={"file": ("photo.jpg", b"\xff\xd8\xff\xe0test-jpeg", "image/jpeg")},
            headers=headers,
        )
        assert up.status_code == 200
        blob_id = up.json()["blob_id"]

        dl = client.get(f"/blob/{blob_id}", headers=headers)
        assert dl.status_code == 200
        assert dl.content == b"\xff\xd8\xff\xe0test-jpeg"
        assert dl.headers["content-type"].startswith("image/jpeg")

        # Ack deletes blob from disk and DB.
        ack = client.post(f"/blob/{blob_id}/ack", headers=headers)
        assert ack.status_code == 200
        assert ack.json()["deleted"] is True
        assert client.get(f"/blob/{blob_id}", headers=headers).status_code == 404
        assert not (tmp_path / "blobs" / blob_id).exists()

        # TTL sweep deletes unacked expired blobs.
        up2 = client.post(
            "/upload",
            files={"file": ("voice.wav", b"RIFF0000", "audio/wav")},
            headers=headers,
        )
        blob2 = up2.json()["blob_id"]
        assert (tmp_path / "blobs" / blob2).exists()
        swept = client.app.state.relay_store.sweep_expired(now=time.time() + 10.0)
        assert swept["deleted_blobs"] == 1
        assert not (tmp_path / "blobs" / blob2).exists()


def test_relay_rate_limiting_and_health_exemption(tmp_path: Path) -> None:
    with _make_client(tmp_path, pair_rate_limit_requests=2, rate_limit_requests=5) as client:
        assert client.post("/pair/start", json={"role": "phone"}).status_code == 200
        assert client.post("/pair/start", json={"role": "phone"}).status_code == 200
        limited = client.post("/pair/start", json={"role": "phone"})
        assert limited.status_code == 429
        assert int(limited.headers["retry-after"]) >= 1

        # Different client IP via X-Forwarded-For has its own bucket.
        other_ip = client.post(
            "/pair/start",
            json={"role": "phone"},
            headers={"X-Forwarded-For": "203.0.113.9"},
        )
        assert other_ip.status_code == 200

        # /health is exempt from rate limits.
        for _ in range(10):
            assert client.get("/health").status_code == 200


def test_relay_postgres_adapter_translates_placeholders_and_schema(tmp_path: Path) -> None:
    import sqlite3

    from relay.db import RelayStore

    class _FakePgConn:
        def __init__(self) -> None:
            self._inner = sqlite3.connect(":memory:", check_same_thread=False)
            self._inner.row_factory = sqlite3.Row
            self.queries: list[str] = []

        def execute(self, sql: str, params=()):
            self.queries.append(sql)
            # Translate Postgres BIGSERIAL & %s back to SQLite for execution check.
            sqlite_sql = sql.replace("BIGSERIAL PRIMARY KEY", "INTEGER PRIMARY KEY AUTOINCREMENT")
            sqlite_sql = sqlite_sql.replace("%s", "?")
            return self._inner.execute(sqlite_sql, params)

        def commit(self) -> None:
            self._inner.commit()

        def close(self) -> None:
            self._inner.close()

    class _FakePgModule:
        def __init__(self) -> None:
            self.conn = _FakePgConn()

        def connect(self, dsn: str) -> _FakePgConn:
            assert dsn.startswith("postgresql://")
            return self.conn

    fake_pg = _FakePgModule()
    store = RelayStore(
        "postgresql://user:pass@ep-cool.neon.tech/neondb",
        str(tmp_path),
        pg_module=fake_pg,
    )
    assert store._is_postgres is True
    store.register_device_direct(
        device_id="dev-pg-1",
        device_name="Laptop",
        role="host",
        key_hash="abc",
    )
    ev = store.append_event(target_role="phone", event_type="ping", payload={"ok": True})
    assert ev["event_id"] == 1
    assert any("%s" in q for q in fake_pg.conn.queries)
    store.close()
