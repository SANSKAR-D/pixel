"""FastAPI Relay Server: pairing, JWT, jobs, WebSockets, presence, fan-out, blobs (P6-01..P6-06)."""

import asyncio
import contextlib
import secrets
import time
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Annotated, Any

from fastapi import (
    Depends,
    FastAPI,
    File,
    Header,
    HTTPException,
    Query,
    Request,
    Response,
    UploadFile,
    WebSocket,
    WebSocketDisconnect,
    status,
)
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from relay.auth import (
    create_jwt,
    generate_pair_code,
    hash_device_key,
    verify_device_key,
    verify_jwt,
)
from relay.config import RelaySettings
from relay.db import DeviceRole, JobStatus, RelayStore
from relay.ratelimit import SlidingWindowRateLimiter


class PairStartRequest(BaseModel):
    role: DeviceRole = "phone"
    ttl_seconds: int | None = None


class PairConfirmRequest(BaseModel):
    code: str
    device_name: str = Field(min_length=1, max_length=100)


class TokenRequest(BaseModel):
    device_id: str
    device_key: str


class CreateJobRequest(BaseModel):
    job_id: str | None = None
    text: str = ""
    audio_ref: str | None = None
    photo_ref: str | None = None
    ttl_seconds: int | None = None


class UpdateJobStatusRequest(BaseModel):
    status: JobStatus
    result: str | None = None
    error: str | None = None


class ConnectionHub:
    """Tracks active WebSocket connections for hosts and phones."""

    def __init__(self) -> None:
        self._hosts: dict[str, WebSocket] = {}
        self._phones: dict[str, WebSocket] = {}
        self._lock = asyncio.Lock()

    async def register(self, role: DeviceRole, device_id: str, ws: WebSocket) -> None:
        async with self._lock:
            target = self._hosts if role == "host" else self._phones
            target[device_id] = ws

    async def unregister(self, role: DeviceRole, device_id: str) -> None:
        async with self._lock:
            target = self._hosts if role == "host" else self._phones
            target.pop(device_id, None)

    async def close_device(self, device_id: str) -> None:
        async with self._lock:
            ws = self._hosts.pop(device_id, None) or self._phones.pop(device_id, None)
        if ws is not None:
            with contextlib.suppress(Exception):
                await ws.close(code=4003, reason="Device revoked")

    def has_active_host(self) -> bool:
        return len(self._hosts) > 0

    def counts(self) -> tuple[int, int]:
        return len(self._hosts), len(self._phones)

    async def broadcast(self, target_role: str, message: dict[str, Any]) -> None:
        async with self._lock:
            if target_role == "host":
                targets = list(self._hosts.items())
            elif target_role == "phone":
                targets = list(self._phones.items())
            else:
                targets = list(self._hosts.items()) + list(self._phones.items())

        for _dev_id, ws in targets:
            with contextlib.suppress(Exception):
                await ws.send_json(message)


def create_relay_app(settings: RelaySettings | None = None) -> FastAPI:
    """Create the Pixel Relay FastAPI application."""
    cfg = settings if settings is not None else RelaySettings()
    store = RelayStore(cfg.db_url, cfg.blob_dir)
    hub = ConnectionHub()

    @asynccontextmanager
    async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
        stop_ev = asyncio.Event()

        async def _sweeper() -> None:
            while not stop_ev.is_set():
                res = store.sweep_expired()
                if res["expired_jobs"] > 0:
                    for ev in store.list_events(since_id=0, target_role="phone", limit=20):
                        if ev["event_type"] == "job_expired":
                            await hub.broadcast("phone", ev)
                with contextlib.suppress(TimeoutError):
                    await asyncio.wait_for(stop_ev.wait(), timeout=cfg.sweep_interval_seconds)

        task = asyncio.create_task(_sweeper())
        try:
            yield
        finally:
            stop_ev.set()
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await task
            store.close()

    app = FastAPI(title="Pixel Relay", version="0.1.0", lifespan=lifespan)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=["*"],
        allow_credentials=False,
        allow_methods=["*"],
        allow_headers=["*"],
    )
    app.state.relay_store = store
    app.state.relay_settings = cfg
    app.state.relay_hub = hub

    api_limiter = SlidingWindowRateLimiter(
        max_requests=cfg.rate_limit_requests,
        window_seconds=cfg.rate_limit_window_seconds,
    )
    auth_limiter = SlidingWindowRateLimiter(
        max_requests=cfg.pair_rate_limit_requests,
        window_seconds=cfg.rate_limit_window_seconds,
    )

    @app.middleware("http")
    async def rate_limit_middleware(request: Request, call_next: Any) -> Response:
        path = request.url.path
        if path == "/health":
            return await call_next(request)
        forwarded = request.headers.get("x-forwarded-for")
        client_ip = (
            forwarded.split(",")[0].strip()
            if forwarded
            else (request.client.host if request.client else "unknown")
        )
        is_auth = path.startswith("/pair/") or path == "/auth/token"
        limiter = auth_limiter if is_auth else api_limiter
        allowed, retry_after = limiter.allow(f"{'auth' if is_auth else 'api'}:{client_ip}")
        if not allowed:
            return JSONResponse(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                content={"detail": "Rate limit exceeded"},
                headers={"Retry-After": str(retry_after)},
            )
        return await call_next(request)

    def _authenticate_token(token: str) -> dict[str, Any]:
        try:
            claims = verify_jwt(token, secret=cfg.jwt_secret)
        except ValueError as exc:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail=str(exc),
            ) from exc
        dev = store.get_device(str(claims["sub"]))
        if dev is None or int(dev["revoked"]) != 0:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Device unknown or revoked",
            )
        return dev

    def require_device(authorization: str | None = Header(default=None)) -> dict[str, Any]:
        if not authorization or not authorization.lower().startswith("bearer "):
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Missing Bearer token",
            )
        return _authenticate_token(authorization.split(" ", 1)[1].strip())

    def _is_host_online() -> bool:
        if hub.has_active_host():
            return True
        last_seen = store.get_latest_host_last_seen()
        if last_seen is None:
            return False
        return (time.time() - last_seen) <= cfg.presence_timeout_seconds

    async def _emit(
        *,
        target_role: DeviceRole | str,
        event_type: str,
        payload: dict[str, Any],
        job_id: str | None = None,
    ) -> dict[str, Any]:
        role = target_role if target_role in ("phone", "host", "all") else "all"
        ev = store.append_event(
            target_role=role,  # type: ignore[arg-type]
            event_type=event_type,
            payload=payload,
            job_id=job_id,
        )
        await hub.broadcast(role, ev)
        return ev

    # -- Health (P6-01) ------------------------------------------------------------

    @app.get("/health")
    def health() -> dict[str, Any]:
        hosts, phones = hub.counts()
        return {"ok": True, "hosts": hosts, "phones": phones}

    # -- Pairing & Auth (P6-02) ----------------------------------------------------

    @app.post("/pair/start")
    def pair_start(
        body: PairStartRequest,
        x_admin_secret: str | None = Header(default=None),
    ) -> dict[str, Any]:
        if cfg.admin_secret is not None and x_admin_secret != cfg.admin_secret:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Invalid admin secret",
            )
        code = generate_pair_code()
        ttl = body.ttl_seconds if body.ttl_seconds is not None else cfg.pair_ttl_seconds
        return store.create_pairing_code(code=code, role=body.role, ttl_seconds=ttl)

    @app.post("/pair/confirm")
    def pair_confirm(body: PairConfirmRequest) -> dict[str, Any]:
        device_key = secrets.token_urlsafe(32)
        try:
            dev = store.confirm_pairing(
                code=body.code,
                device_name=body.device_name,
                key_hash=hash_device_key(device_key),
            )
        except ValueError as exc:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc

        token = create_jwt(
            device_id=dev["device_id"],
            role=dev["role"],
            secret=cfg.jwt_secret,
            ttl_seconds=cfg.jwt_ttl_seconds,
        )
        return {
            **dev,
            "device_key": device_key,
            "access_token": token,
            "token_type": "bearer",
        }

    @app.post("/auth/token")
    def exchange_token(body: TokenRequest) -> dict[str, Any]:
        dev = store.get_device(body.device_id)
        if (
            dev is None
            or int(dev["revoked"]) != 0
            or not verify_device_key(body.device_key, str(dev["key_hash"]))
        ):
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Invalid device credentials",
            )
        token = create_jwt(
            device_id=str(dev["device_id"]),
            role=str(dev["role"]),
            secret=cfg.jwt_secret,
            ttl_seconds=cfg.jwt_ttl_seconds,
        )
        return {"access_token": token, "token_type": "bearer"}

    CallerDep = Annotated[dict[str, Any], Depends(require_device)]

    @app.post("/devices/{device_id}/revoke")
    async def revoke_device(
        device_id: str,
        _caller: CallerDep,
    ) -> dict[str, Any]:
        ok = store.revoke_device(device_id)
        if not ok:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Device not found")
        await hub.close_device(device_id)
        return {"revoked": True, "device_id": device_id}

    # -- Jobs & Presence (P6-03, P6-04) --------------------------------------------

    @app.get("/presence")
    def get_presence(_caller: CallerDep) -> dict[str, Any]:
        hosts, phones = hub.counts()
        return {
            "host_online": _is_host_online(),
            "last_seen": store.get_latest_host_last_seen(),
            "active_hosts": hosts,
            "active_phones": phones,
        }

    @app.post("/jobs")
    async def create_job(
        body: CreateJobRequest,
        caller: CallerDep,
    ) -> dict[str, Any]:
        ttl = body.ttl_seconds if body.ttl_seconds is not None else cfg.job_ttl_seconds
        job, created_new = store.create_job(
            device_id=str(caller["device_id"]),
            text=body.text,
            audio_ref=body.audio_ref,
            photo_ref=body.photo_ref,
            job_id=body.job_id,
            ttl_seconds=ttl,
        )
        if created_new:
            if hub.has_active_host():
                job = store.transition_job(job["job_id"], "delivered")
            await _emit(
                target_role="host",
                event_type="job_created",
                payload=job,
                job_id=job["job_id"],
            )
            await _emit(
                target_role="phone",
                event_type="job_status",
                payload={"job_id": job["job_id"], "status": job["status"]},
                job_id=job["job_id"],
            )
        return job

    @app.get("/jobs")
    def list_jobs(
        _caller: CallerDep,
        status_filter: str | None = Query(default=None, alias="status"),
    ) -> dict[str, Any]:
        return {"jobs": store.list_jobs(status=status_filter)}

    @app.get("/jobs/{job_id}")
    def get_job(
        job_id: str,
        _caller: CallerDep,
    ) -> dict[str, Any]:
        job = store.get_job(job_id)
        if job is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Job not found")
        return job

    @app.delete("/jobs/{job_id}")
    def delete_job(
        job_id: str,
        _caller: CallerDep,
    ) -> dict[str, Any]:
        if not store.delete_job(job_id):
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Job not found")
        return {"deleted": True, "job_id": job_id}

    @app.delete("/jobs")
    def clear_pending_jobs(
        _caller: CallerDep,
        all_jobs: bool = Query(default=False, alias="all"),
    ) -> dict[str, Any]:
        statuses = (
            ("queued", "delivered", "running", "done", "failed", "expired")
            if all_jobs
            else ("queued", "delivered", "running")
        )
        deleted = store.clear_jobs(statuses)
        return {"deleted": deleted}

    @app.post("/jobs/{job_id}/status")
    async def update_job_status(
        job_id: str,
        body: UpdateJobStatusRequest,
        _caller: CallerDep,
    ) -> dict[str, Any]:
        try:
            job = store.transition_job(
                job_id,
                body.status,
                result=body.result,
                error=body.error,
            )
        except KeyError as exc:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc

        await _emit(
            target_role="phone",
            event_type="job_status",
            payload={
                "job_id": job["job_id"],
                "status": job["status"],
                "result": job["result"],
                "error": job["error"],
            },
            job_id=job["job_id"],
        )
        return job

    @app.get("/events")
    def get_events(
        caller: CallerDep,
        since_id: int = 0,
    ) -> dict[str, Any]:
        return {
            "events": store.list_events(since_id=since_id, target_role=str(caller["role"])),
        }

    # -- Blobs (P6-06) -------------------------------------------------------------

    @app.post("/upload")
    async def upload_blob(
        caller: CallerDep,
        file: Annotated[UploadFile, File(...)],
    ) -> dict[str, Any]:
        data = await file.read()
        if len(data) > cfg.max_blob_bytes:
            raise HTTPException(
                status_code=status.HTTP_413_CONTENT_TOO_LARGE,
                detail=f"Blob exceeds {cfg.max_blob_bytes} bytes",
            )
        return store.save_blob(
            device_id=str(caller["device_id"]),
            data=data,
            content_type=file.content_type or "application/octet-stream",
            ttl_seconds=cfg.blob_ttl_seconds,
        )

    @app.get("/blob/{blob_id}")
    def download_blob(
        blob_id: str,
        _caller: CallerDep,
    ) -> Response:
        res = store.get_blob(blob_id)
        if res is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Blob not found")
        meta, data = res
        return Response(content=data, media_type=str(meta["content_type"]))

    @app.post("/blob/{blob_id}/ack")
    def ack_blob(
        blob_id: str,
        _caller: CallerDep,
    ) -> dict[str, Any]:
        if not store.ack_blob(blob_id):
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Blob not found")
        return {"deleted": True, "blob_id": blob_id}

    # -- WebSockets (P6-04, P6-05) -------------------------------------------------

    async def _ws_auth(ws: WebSocket, expected_role: DeviceRole) -> dict[str, Any] | None:
        token = ws.query_params.get("token")
        if not token:
            auth = ws.headers.get("authorization", "")
            if auth.lower().startswith("bearer "):
                token = auth.split(" ", 1)[1].strip()
        if not token:
            await ws.close(code=4001, reason="Missing token")
            return None
        try:
            dev = _authenticate_token(token)
        except HTTPException:
            await ws.close(code=4001, reason="Unauthorized")
            return None
        if dev["role"] != expected_role:
            await ws.close(code=4003, reason="Invalid role")
            return None
        return dev

    @app.websocket("/ws/host")
    async def ws_host(ws: WebSocket) -> None:
        dev = await _ws_auth(ws, "host")
        if dev is None:
            return
        dev_id = str(dev["device_id"])
        await ws.accept()
        store.touch_device(dev_id)
        await hub.register("host", dev_id, ws)

        try:
            # Push any queued jobs immediately on host connect.
            for job in store.list_jobs(status="queued"):
                delivered = store.transition_job(job["job_id"], "delivered")
                await ws.send_json(
                    {
                        "event_id": 0,
                        "event_type": "job_created",
                        "job_id": delivered["job_id"],
                        "payload": delivered,
                    }
                )
                await _emit(
                    target_role="phone",
                    event_type="job_status",
                    payload={"job_id": delivered["job_id"], "status": "delivered"},
                    job_id=delivered["job_id"],
                )

            while True:
                msg = await ws.receive_json()
                store.touch_device(dev_id)
                mtype = msg.get("type")
                if mtype == "heartbeat":
                    await ws.send_json({"type": "heartbeat_ack", "ts": time.time()})
                elif mtype == "job_status":
                    jid = str(msg["job_id"])
                    new_st = msg["status"]
                    updated = store.transition_job(
                        jid,
                        new_st,
                        result=msg.get("result"),
                        error=msg.get("error"),
                    )
                    await _emit(
                        target_role="phone",
                        event_type="job_status",
                        payload={
                            "job_id": updated["job_id"],
                            "status": updated["status"],
                            "result": updated["result"],
                            "error": updated["error"],
                        },
                        job_id=jid,
                    )
                elif mtype in ("job_event", "approval_request"):
                    await _emit(
                        target_role="phone",
                        event_type=str(mtype),
                        payload=dict(msg.get("payload") or msg),
                        job_id=msg.get("job_id"),
                    )
        except WebSocketDisconnect:
            pass
        finally:
            await hub.unregister("host", dev_id)

    @app.websocket("/ws/phone")
    async def ws_phone(ws: WebSocket) -> None:
        dev = await _ws_auth(ws, "phone")
        if dev is None:
            return
        dev_id = str(dev["device_id"])
        await ws.accept()
        store.touch_device(dev_id)
        await hub.register("phone", dev_id, ws)

        try:
            last_id = int(ws.query_params.get("last_event_id", "0"))
            for ev in store.list_events(since_id=last_id, target_role="phone"):
                await ws.send_json(ev)

            while True:
                msg = await ws.receive_json()
                store.touch_device(dev_id)
                mtype = msg.get("type")
                if mtype == "heartbeat":
                    await ws.send_json(
                        {
                            "type": "heartbeat_ack",
                            "host_online": _is_host_online(),
                            "ts": time.time(),
                        }
                    )
                elif mtype == "approval_response":
                    await _emit(
                        target_role="host",
                        event_type="approval_response",
                        payload=dict(msg.get("payload") or msg),
                        job_id=msg.get("job_id"),
                    )
        except WebSocketDisconnect:
            pass
        finally:
            await hub.unregister("phone", dev_id)

    return app


app = create_relay_app()
