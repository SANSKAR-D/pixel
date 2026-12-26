"""Phase 6 Relay, Connector, Sidecar, and Security eval suite (P6-24..P6-28, Gate 6)."""

from __future__ import annotations

import argparse
import asyncio
import contextlib
import json
import os
import socket
import subprocess
import tempfile
import time
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import httpx
import uvicorn

from evals.suites.voice_perf import percentile
from pixel.config import PixelConfig, load_config
from pixel.gateway import RelayClient, RelayJobHandler, run_gateway
from relay.app import create_relay_app
from relay.config import RelaySettings

DEFAULT_REPORT_PATH = Path(__file__).resolve().parents[1] / "reports" / "phase6_relay_latest.json"


def _find_free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


class _LocalRelayServer:
    """Runs `relay.app` on `127.0.0.1:<free_port>` as an async task on the main loop."""

    def __init__(self, tmp_dir: Path) -> None:
        self.port = _find_free_port()
        self.base_url = f"http://127.0.0.1:{self.port}"
        self.blob_dir = tmp_dir / "blobs"
        settings = RelaySettings(
            db_url=f"sqlite:///{tmp_dir / 'relay_eval.db'}",
            blob_dir=str(self.blob_dir),
            jwt_secret="eval-relay-secret-32-bytes-long!!",
            presence_timeout_seconds=1.0,
            sweep_interval_seconds=60.0,
            rate_limit_requests=10_000,
            pair_rate_limit_requests=1000,
        )
        self.app = create_relay_app(settings)
        self._server = uvicorn.Server(
            uvicorn.Config(self.app, host="127.0.0.1", port=self.port, log_level="error")
        )
        self._server.install_signal_handlers = lambda: None  # type: ignore[method-assign]
        self._task: asyncio.Task[None] | None = None

    async def __aenter__(self) -> _LocalRelayServer:
        self._task = asyncio.create_task(self._server.serve())
        deadline = time.monotonic() + 10.0
        async with httpx.AsyncClient(
            base_url=self.base_url,
            timeout=1.0,
            trust_env=False,
        ) as probe:
            while time.monotonic() < deadline:
                if self._server.started:
                    try:
                        if (await probe.get("/health")).status_code == 200:
                            return self
                    except Exception:
                        pass
                await asyncio.sleep(0.05)
        raise RuntimeError("Local relay server failed to start")

    async def __aexit__(self, *_exc: object) -> None:
        self._server.should_exit = True
        if self._task is not None:
            with contextlib.suppress(Exception):
                await asyncio.wait_for(self._task, timeout=5.0)
        self.app.state.relay_store.close()


class _StubRunner:
    async def run_async(self, *, user_id: str, session_id: str, new_message):
        del user_id, session_id
        text = new_message.parts[0].text
        yield SimpleNamespace(
            content=SimpleNamespace(
                parts=[
                    SimpleNamespace(
                        function_call=None,
                        function_response=None,
                        text=f"ack:{text}",
                    )
                ]
            )
        )


def _measure_idle_ram_mb() -> float | None:
    try:
        proc = subprocess.run(
            [
                "powershell",
                "-NoProfile",
                "-Command",
                f"(Get-Process -Id {os.getpid()}).WorkingSet64 / 1MB",
            ],
            capture_output=True,
            text=True,
            timeout=5,
            check=False,
        )
        if proc.returncode == 0 and proc.stdout.strip():
            return round(float(proc.stdout.strip()), 2)
    except Exception:
        pass
    return None


async def _run_async_eval(
    *,
    total_jobs: int,
    offline_jobs: int,
    disconnects: int,
    photo_uploads: int,
) -> dict[str, Any]:
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
        tmp_dir = Path(tmp)
        async with _LocalRelayServer(tmp_dir) as srv:
            async with httpx.AsyncClient(
                base_url=srv.base_url,
                timeout=15.0,
                trust_env=False,
            ) as http:
                h_code = (await http.post("/pair/start", json={"role": "host"})).json()["code"]
                host = (
                    await http.post(
                        "/pair/confirm",
                        json={"code": h_code, "device_name": "EvalLaptop"},
                    )
                ).json()

                p_code = (await http.post("/pair/start", json={"role": "phone"})).json()["code"]
                phone = (
                    await http.post(
                        "/pair/confirm",
                        json={"code": p_code, "device_name": "EvalPhone"},
                    )
                ).json()
                p_headers = {"Authorization": f"Bearer {phone['access_token']}"}

                # P6-27: Security checks (unpaired / wrong token / revoked / loopback-only)
                unauth_code = (await http.get("/presence")).status_code
                bad_tok_code = (
                    await http.get("/presence", headers={"Authorization": "Bearer bad.tok.en"})
                ).status_code

                r_code = (await http.post("/pair/start", json={"role": "phone"})).json()["code"]
                rev_dev = (
                    await http.post(
                        "/pair/confirm",
                        json={"code": r_code, "device_name": "RevokedPhone"},
                    )
                ).json()
                rev_headers = {"Authorization": f"Bearer {rev_dev['access_token']}"}
                await http.post(f"/devices/{rev_dev['device_id']}/revoke", headers=rev_headers)
                revoked_code = (await http.get("/presence", headers=rev_headers)).status_code

                loopback_blocked = False
                bad_cfg = PixelConfig()
                bad_cfg.app.host = "0.0.0.0"
                try:
                    run_gateway(bad_cfg)
                except ValueError:
                    loopback_blocked = True

                # P6-25: Presence accuracy when host is offline
                pres_resp = (await http.get("/presence", headers=p_headers)).json()
                pres_offline = pres_resp["host_online"]

                # P6-24: 20 offline jobs queued before host connects
                job_started_at: dict[str, float] = {}
                exec_counts: dict[str, int] = {}
                hop_latencies_ms: list[float] = []
                done_events: dict[str, asyncio.Event] = {}

                for i in range(offline_jobs):
                    jid = f"eval-job-{i}"
                    done_events[jid] = asyncio.Event()
                    job_started_at[jid] = time.perf_counter()
                    await http.post(
                        "/jobs",
                        json={"job_id": jid, "text": f"msg-{i}"},
                        headers=p_headers,
                    )

                holder: dict[str, RelayJobHandler] = {}

                async def _on_job(job: dict[str, Any]) -> None:
                    jid = str(job["job_id"])
                    handled = await holder["h"].handle_job(job)
                    if handled:
                        exec_counts[jid] = exec_counts.get(jid, 0) + 1
                        if jid in job_started_at:
                            hop_latencies_ms.append(
                                (time.perf_counter() - job_started_at[jid]) * 1000.0
                            )
                        if jid in done_events:
                            done_events[jid].set()

                client = RelayClient(
                    base_url=srv.base_url,
                    device_id=host["device_id"],
                    device_key=host["device_key"],
                    on_job=_on_job,
                    heartbeat_interval_seconds=0.5,
                    reconnect_base_seconds=0.1,
                    reconnect_max_seconds=0.5,
                )
                handler = RelayJobHandler(
                    relay_client=client,
                    runner=_StubRunner(),
                    state_db_path=tmp_dir / "state.db",
                )
                holder["h"] = handler

                t_connect = time.perf_counter()
                ws_task = asyncio.create_task(client.run_forever())
                await asyncio.wait_for(
                    asyncio.gather(
                        *(done_events[f"eval-job-{i}"].wait() for i in range(offline_jobs))
                    ),
                    timeout=10.0,
                )
                reconnect_delivery_s = time.perf_counter() - t_connect
                pres_online = (await http.get("/presence", headers=p_headers)).json()["host_online"]

                # Remaining online jobs + forced disconnects
                remaining = total_jobs - offline_jobs
                disconnect_every = (
                    max(1, remaining // max(1, disconnects)) if disconnects else remaining + 1
                )
                forced_done = 0
                for j in range(offline_jobs, total_jobs):
                    jid = f"eval-job-{j}"
                    done_events[jid] = asyncio.Event()
                    job_started_at[jid] = time.perf_counter()
                    await http.post(
                        "/jobs",
                        json={"job_id": jid, "text": f"msg-{j}"},
                        headers=p_headers,
                    )
                    if forced_done < disconnects and (j - offline_jobs + 1) % disconnect_every == 0:
                        forced_done += 1
                        if client._ws is not None:
                            await client._ws.close()
                    await asyncio.wait_for(done_events[jid].wait(), timeout=10.0)

                # Wait briefly for final job_status('done') frames to flush.
                await asyncio.sleep(0.2)

                # P6-26: 50 photo uploads timing + verify relay storage cleaned
                photo_latencies_s: list[float] = []
                sample_jpg = b"\xff\xd8\xff\xe0" + (b"0" * 4096)
                for p_idx in range(photo_uploads):
                    t0 = time.perf_counter()
                    up = await http.post(
                        "/upload",
                        files={"file": (f"p{p_idx}.jpg", sample_jpg, "image/jpeg")},
                        headers=p_headers,
                    )
                    bid = up.json()["blob_id"]
                    data = await client.download_and_ack_blob(bid)
                    assert len(data) == len(sample_jpg)
                    photo_latencies_s.append(time.perf_counter() - t0)

                remaining_blobs = len(list(srv.blob_dir.iterdir()))

                client.stop()
                ws_task.cancel()
                with contextlib.suppress(asyncio.CancelledError):
                    await ws_task
                handler.close()

                lost_jobs = sum(
                    1 for i in range(total_jobs) if exec_counts.get(f"eval-job-{i}", 0) == 0
                )
                dupe_jobs = sum(1 for c in exec_counts.values() if c > 1)

                return {
                    "total_jobs": total_jobs,
                    "offline_jobs": offline_jobs,
                    "forced_disconnects": forced_done,
                    "lost_jobs": lost_jobs,
                    "dupe_jobs": dupe_jobs,
                    "hop_p50_ms": round(percentile(hop_latencies_ms, 50.0), 2),
                    "hop_p95_ms": round(percentile(hop_latencies_ms, 95.0), 2),
                    "reconnect_delivery_s": round(reconnect_delivery_s, 3),
                    "presence_accurate": (pres_offline is False and pres_online is True),
                    "photo_uploads": photo_uploads,
                    "photo_p95_s": round(percentile(photo_latencies_s, 95.0), 4),
                    "remaining_blobs": remaining_blobs,
                    "security_passed": (
                        unauth_code == 401
                        and bad_tok_code == 401
                        and revoked_code == 401
                        and loopback_blocked
                        and load_config().app.host == "127.0.0.1"
                    ),
                }


def _run_sidecar_restart_check() -> tuple[bool, int]:
    repo_root = Path(__file__).resolve().parents[2]
    proc = subprocess.run(
        ["node", "--test", str(repo_root / "desktop" / "tests" / "sidecar.test.mjs")],
        capture_output=True,
        text=True,
        timeout=20,
        check=False,
    )
    passed = proc.returncode == 0
    return passed, 10 if passed else 0


def run_phase6_eval(
    *,
    total_jobs: int = 100,
    offline_jobs: int = 20,
    disconnects: int = 10,
    photo_uploads: int = 50,
    report_path: Path | None = DEFAULT_REPORT_PATH,
    enforce_thresholds: bool = True,
) -> dict[str, Any]:
    """Run P6-24..P6-28 evals and assert all Gate 6 targets."""
    metrics = asyncio.run(
        _run_async_eval(
            total_jobs=total_jobs,
            offline_jobs=offline_jobs,
            disconnects=disconnects,
            photo_uploads=photo_uploads,
        )
    )
    sidecar_ok, sidecar_restarts = _run_sidecar_restart_check()
    metrics["sidecar_restarts"] = sidecar_restarts
    metrics["sidecar_passed"] = sidecar_ok
    metrics["idle_ram_mb"] = _measure_idle_ram_mb()

    if report_path is not None:
        report_path.parent.mkdir(parents=True, exist_ok=True)
        report_path.write_text(json.dumps(metrics, indent=2) + "\n", encoding="utf-8")

    if enforce_thresholds:
        if metrics["lost_jobs"] != 0 or metrics["dupe_jobs"] != 0:
            raise AssertionError(
                f"lost={metrics['lost_jobs']} dupe={metrics['dupe_jobs']} (expected 0/0)"
            )
        if metrics["hop_p50_ms"] >= 1000.0:
            raise AssertionError(f"hop_p50_ms {metrics['hop_p50_ms']} >= 1000 ms")
        if metrics["reconnect_delivery_s"] > 5.0:
            raise AssertionError(f"reconnect_delivery_s {metrics['reconnect_delivery_s']} > 5.0 s")
        if not metrics["presence_accurate"]:
            raise AssertionError("presence accuracy check failed")
        if metrics["photo_p95_s"] > 5.0 or metrics["remaining_blobs"] != 0:
            raise AssertionError(
                f"photo_p95_s={metrics['photo_p95_s']} remaining_blobs={metrics['remaining_blobs']}"
            )
        if not metrics["security_passed"]:
            raise AssertionError("security check failed")
        if not metrics["sidecar_passed"] or metrics["sidecar_restarts"] < 10:
            raise AssertionError("sidecar 10/10 restart check failed")

    return metrics


def main() -> None:
    parser = argparse.ArgumentParser(description="Run Phase 6 Gate eval suite (P6-24..P6-28)")
    parser.add_argument("--jobs", type=int, default=100)
    parser.add_argument("--offline", type=int, default=20)
    parser.add_argument("--disconnects", type=int, default=10)
    parser.add_argument("--photos", type=int, default=50)
    parser.add_argument("--no-enforce", action="store_true")
    args = parser.parse_args()

    rep = run_phase6_eval(
        total_jobs=args.jobs,
        offline_jobs=args.offline,
        disconnects=args.disconnects,
        photo_uploads=args.photos,
        enforce_thresholds=not args.no_enforce,
    )
    print(
        f"phase6_relay: jobs={rep['total_jobs']} lost={rep['lost_jobs']} dupe={rep['dupe_jobs']} "
        f"hop_p50={rep['hop_p50_ms']}ms reconnect={rep['reconnect_delivery_s']}s "
        f"photo_p95={rep['photo_p95_s']}s blobs_left={rep['remaining_blobs']} "
        f"sidecar={rep['sidecar_restarts']}/10 ram={rep['idle_ram_mb']}MB"
    )


if __name__ == "__main__":
    main()
