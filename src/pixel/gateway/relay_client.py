"""Outbound WebSocket relay client for the Pixel laptop core (P6-09)."""

from __future__ import annotations

import asyncio
import contextlib
import json
import time
from collections.abc import Awaitable, Callable
from typing import Any

import httpx
import websockets

JobHandler = Callable[[dict[str, Any]], Awaitable[None]]
MessageHandler = Callable[[dict[str, Any]], Awaitable[None]]


def http_to_ws_url(base_url: str) -> str:
    """Convert an `http(s)://` relay base URL into a `ws(s)://` URL."""
    url = base_url.strip().rstrip("/")
    if url.startswith("https://"):
        return "wss://" + url[len("https://") :]
    if url.startswith("http://"):
        return "ws://" + url[len("http://") :]
    if url.startswith(("wss://", "ws://")):
        return url
    raise ValueError(f"Unsupported relay URL scheme: {base_url!r}")


class RelayClient:
    """Connects outbound from the laptop core to the Pixel Relay server."""

    def __init__(
        self,
        *,
        base_url: str,
        device_id: str,
        device_key: str,
        on_job: JobHandler,
        on_approval_response: MessageHandler | None = None,
        heartbeat_interval_seconds: float = 5.0,
        reconnect_base_seconds: float = 1.0,
        reconnect_max_seconds: float = 30.0,
        http_transport: httpx.AsyncBaseTransport | None = None,
        ws_connect: Any = None,
    ) -> None:
        self.base_url = base_url.strip().rstrip("/")
        self.device_id = device_id
        self.device_key = device_key
        self.on_job = on_job
        self.on_approval_response = on_approval_response
        self.heartbeat_interval_seconds = heartbeat_interval_seconds
        self.reconnect_base_seconds = reconnect_base_seconds
        self.reconnect_max_seconds = reconnect_max_seconds
        self._http_transport = http_transport
        self._ws_connect = ws_connect or websockets.connect

        self._stop_event = asyncio.Event()
        self._connected_event = asyncio.Event()
        self._ws: Any = None
        self._token: str | None = None
        self._last_event_id: int = 0
        self._job_tasks: set[asyncio.Task[None]] = set()
        self.last_ack_at: float | None = None
        self.connect_count = 0

    def _http_client(self) -> httpx.AsyncClient:
        is_local = self.base_url.startswith(("http://127.0.0.1", "http://localhost"))
        return httpx.AsyncClient(
            base_url=self.base_url,
            transport=self._http_transport,
            timeout=30.0,
            trust_env=not is_local,
        )

    async def fetch_token(self) -> str:
        """Exchange `(device_id, device_key)` for a short-lived relay JWT."""
        async with self._http_client() as client:
            resp = await client.post(
                "/auth/token",
                json={"device_id": self.device_id, "device_key": self.device_key},
            )
            resp.raise_for_status()
            token = str(resp.json()["access_token"])
            self._token = token
            return token

    async def pull_queued_jobs(self, token: str | None = None) -> list[dict[str, Any]]:
        """Pull `queued` and unacknowledged `delivered` jobs from the relay HTTP API."""
        tok = token or self._token or await self.fetch_token()
        jobs: list[dict[str, Any]] = []
        async with self._http_client() as client:
            for status_name in ("queued", "delivered"):
                resp = await client.get(
                    "/jobs",
                    params={"status": status_name},
                    headers={"Authorization": f"Bearer {tok}"},
                )
                resp.raise_for_status()
                jobs.extend(resp.json().get("jobs", []))
        return jobs

    async def pull_host_events(self, token: str | None = None) -> None:
        """Pull missed host events (such as `approval_response`) from `/events`."""
        tok = token or self._token or await self.fetch_token()
        async with self._http_client() as client:
            resp = await client.get(
                "/events",
                params={"since_id": self._last_event_id},
                headers={"Authorization": f"Bearer {tok}"},
            )
            resp.raise_for_status()
            events = resp.json().get("events", [])
        for ev in events:
            if not isinstance(ev, dict):
                continue
            eid = ev.get("event_id")
            if isinstance(eid, int) and eid > self._last_event_id:
                self._last_event_id = eid
            if (
                ev.get("event_type") == "approval_response"
                and self.on_approval_response is not None
            ):
                await self.on_approval_response(ev)

    async def download_and_ack_blob(
        self,
        blob_id: str,
        token: str | None = None,
    ) -> bytes:
        """Download a temporary media blob and ack it so the relay deletes it."""
        tok = token or self._token or await self.fetch_token()
        headers = {"Authorization": f"Bearer {tok}"}
        async with self._http_client() as client:
            resp = await client.get(f"/blob/{blob_id}", headers=headers)
            resp.raise_for_status()
            data = resp.content
            ack = await client.post(f"/blob/{blob_id}/ack", headers=headers)
            ack.raise_for_status()
            return data

    async def send_json(self, payload: dict[str, Any]) -> None:
        """Send a JSON frame over the active host WebSocket."""
        if (
            self._ws is None
            and not self._stop_event.is_set()
            and self._ws_connect is websockets.connect
        ):
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(self._connected_event.wait(), timeout=15.0)
        if self._ws is None:
            raise RuntimeError("Relay WebSocket is not connected")
        await self._ws.send(json.dumps(payload))

    async def send_job_status(
        self,
        job_id: str,
        status: str,
        *,
        result: str | None = None,
        error: str | None = None,
    ) -> None:
        """Report job lifecycle transitions (`running`/`done`/`failed`) to the relay."""
        await self.send_json(
            {
                "type": "job_status",
                "job_id": job_id,
                "status": status,
                "result": result,
                "error": error,
            }
        )

    async def send_job_event(
        self,
        job_id: str,
        event_type: str,
        payload: dict[str, Any],
    ) -> None:
        """Forward an orchestrator stream event (`job_event` / `approval_request`)."""
        await self.send_json(
            {
                "type": event_type,
                "job_id": job_id,
                "payload": payload,
            }
        )

    async def _handle_ws_message(self, raw: str | bytes) -> None:
        msg = json.loads(raw)
        if isinstance(msg.get("event_id"), int) and msg["event_id"] > self._last_event_id:
            self._last_event_id = msg["event_id"]
        etype = msg.get("event_type") or msg.get("type")
        if etype == "heartbeat_ack":
            self.last_ack_at = time.monotonic()
            return
        print(f"[relay] ws recv: {etype}")
        if etype == "job_created":
            job = msg.get("payload")
            if isinstance(job, dict):
                self._spawn_job_task(job)
            return
        if etype == "approval_response" and self.on_approval_response is not None:
            await self.on_approval_response(msg)

    def _spawn_job_task(self, job: dict[str, Any]) -> None:
        # Run job execution concurrently so the WS loop keeps reading approval_response frames.
        task = asyncio.create_task(self.on_job(job))
        self._job_tasks.add(task)

        def _on_done(t: asyncio.Task[Any]) -> None:
            self._job_tasks.discard(t)
            if not t.cancelled() and (exc := t.exception()) is not None:
                print(f"[relay] job task crashed: {exc!r}")

        task.add_done_callback(_on_done)

    async def connect_once(self) -> None:
        """Authenticate, open outbound `/ws/host`, pull queued jobs, and stream events."""
        token = await self.fetch_token()
        ws_url = f"{http_to_ws_url(self.base_url)}/ws/host?token={token}"
        connect_kwargs: dict[str, Any] = (
            {"ping_interval": 30, "ping_timeout": 60, "open_timeout": 45}
            if self._ws_connect is websockets.connect
            else {}
        )
        if self._ws_connect is websockets.connect and ws_url.startswith(
            ("ws://127.0.0.1", "ws://localhost")
        ):
            connect_kwargs["proxy"] = None
        async with self._ws_connect(ws_url, **connect_kwargs) as ws:
            self._ws = ws
            self.last_ack_at = time.monotonic()
            self._connected_event.set()
            self.connect_count += 1
            print(f"[relay] connected to {self.base_url} (attempt #{self.connect_count})")

            pulled = await self.pull_queued_jobs(token)
            if pulled:
                print(f"[relay] pulled {len(pulled)} pending job(s)")
            for job in pulled:
                self._spawn_job_task(job)
            if self._ws_connect is websockets.connect:
                with contextlib.suppress(Exception):
                    await self.pull_host_events(token)

            ack_timeout = max(20.0, self.heartbeat_interval_seconds * 4.0)

            async def _heartbeat_loop() -> None:
                tick = 0
                while not self._stop_event.is_set():
                    await asyncio.sleep(self.heartbeat_interval_seconds)
                    if self._stop_event.is_set():
                        break
                    if (
                        self._ws_connect is websockets.connect
                        and self.last_ack_at is not None
                        and (time.monotonic() - self.last_ack_at) > ack_timeout
                    ):
                        print("[relay] heartbeat ack timeout; closing socket to reconnect")
                        with contextlib.suppress(Exception):
                            await ws.close()
                        break
                    await self.send_json({"type": "heartbeat"})
                    tick += 1
                    if self._ws_connect is websockets.connect and self._token:
                        with contextlib.suppress(Exception):
                            await self.pull_host_events(self._token)
                        if tick % 2 == 0:
                            with contextlib.suppress(Exception):
                                for job in await self.pull_queued_jobs(self._token):
                                    self._spawn_job_task(job)

            hb_task = asyncio.create_task(_heartbeat_loop())
            try:
                async for raw in ws:
                    if self._stop_event.is_set():
                        break
                    await self._handle_ws_message(raw)
                # Exit immediately on real WS drops so run_forever can reconnect.
                if self._job_tasks and (
                    self._stop_event.is_set() or self._ws_connect is not websockets.connect
                ):
                    await asyncio.gather(*list(self._job_tasks), return_exceptions=True)
            finally:
                self._connected_event.clear()
                hb_task.cancel()
                with contextlib.suppress(asyncio.CancelledError):
                    await hb_task
                self._ws = None

    def next_backoff_seconds(self, attempt: int) -> float:
        """Compute capped exponential backoff delay for `attempt` (0-indexed)."""
        delay = self.reconnect_base_seconds * (2.0**attempt)
        return min(self.reconnect_max_seconds, delay)

    async def run_forever(self) -> None:
        """Maintain the outbound relay connection with exponential backoff until `stop()`."""
        self._stop_event.clear()
        attempt = 0
        while not self._stop_event.is_set():
            prev_connects = self.connect_count
            try:
                await self.connect_once()
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                print(f"[relay] disconnected: {exc!r}")
            if self._stop_event.is_set():
                break
            if self.connect_count > prev_connects:
                attempt = 0
            delay = self.next_backoff_seconds(attempt)
            attempt += 1
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(self._stop_event.wait(), timeout=delay)

    def stop(self) -> None:
        """Signal `run_forever()` and active heartbeat loops to exit."""
        self._stop_event.set()
