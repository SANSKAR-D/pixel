"""Gateway v0: FastAPI app serving `WS /ws/session`, minimal chat UI, and HITL approval."""

from __future__ import annotations

import asyncio
import contextlib
import hmac
import json
import os
import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

import uvicorn
from fastapi import FastAPI, HTTPException, Query, Request, WebSocket, WebSocketDisconnect
from fastapi.responses import HTMLResponse
from fastapi.staticfiles import StaticFiles
from google.adk.agents import LlmAgent
from google.adk.runners import Runner
from google.adk.sessions import InMemorySessionService
from google.adk.tools import FunctionTool
from google.genai import types

from pixel.agents.coder import create_coder_tool
from pixel.agents.device import create_device_tool
from pixel.agents.games import create_games_tool
from pixel.agents.memory import create_memory_tool
from pixel.agents.orchestrator import create_orchestrator
from pixel.agents.research import create_research_tool
from pixel.config import PixelConfig, load_config
from pixel.hitl import ApprovalManager, ApprovalRequest
from pixel.policy import (
    make_guardrail_before_model_callback,
    make_secret_scrubber_after_model_callback,
    make_t2_before_tool_callback,
)
from pixel.tools import create_skill_tools, create_t2_tools
from pixel.tools.games import GAME_ALIASES, RockPaperScissorsGame, make_game
from pixel.tools.inbox import save_inbox_attachment

from .relay_client import RelayClient
from .relay_handler import RelayJobHandler

DEFAULT_WEB_DIR = Path(__file__).resolve().parents[3] / "clients" / "web"


def create_app(
    config: PixelConfig | None = None,
    *,
    agent: LlmAgent | None = None,
    web_dir: Path | None = None,
    approval_manager: ApprovalManager | None = None,
) -> FastAPI:
    """Create the Pixel Gateway FastAPI application."""
    cfg = config if config is not None else load_config()
    resolved_web_dir = web_dir if web_dir is not None else DEFAULT_WEB_DIR
    active_ws: set[WebSocket] = set()

    relay_handler_holder: dict[str, RelayJobHandler] = {}

    async def _broadcast_approval(req: ApprovalRequest) -> None:
        args = dict(req.args)
        if req.tool_name == "code_task_apply" and args.get("task_id"):
            from pixel.tools.coding import get_task_approval_context

            ctx = await get_task_approval_context(str(args["task_id"]))
            if ctx:
                args.update(ctx)
        enriched = ApprovalRequest(
            request_id=req.request_id,
            tool_name=req.tool_name,
            args=args,
            tier=req.tier,
            created_at=req.created_at,
        )
        frame = {
            "type": "approval_request",
            "request_id": enriched.request_id,
            "tool_name": enriched.tool_name,
            "args": enriched.args,
            "tier": enriched.tier,
        }
        rh = relay_handler_holder.get("handler")
        if rh is not None and rh._active_job_id is not None:
            with contextlib.suppress(Exception):
                await rh.forward_approval_request(enriched)
        else:
            for ws in list(active_ws):
                with contextlib.suppress(Exception):
                    await ws.send_json(frame)

    manager = (
        approval_manager
        if approval_manager is not None
        else ApprovalManager(default_timeout=120.0, prompt_callback=_broadcast_approval)
    )
    if agent is not None:
        resolved_agent = agent
    else:
        resolved_agent = create_orchestrator(
            config=cfg,
            tools=[
                create_research_tool(config=cfg, approval_manager=manager),
                create_coder_tool(config=cfg, approval_manager=manager),
                create_memory_tool(config=cfg),
                create_device_tool(config=cfg),
                create_games_tool(config=cfg),
                *[FunctionTool(t) for t in create_skill_tools(cfg.paths.skills_dirs)],
                *[FunctionTool(t) for t in create_t2_tools(allowed_roots=cfg.paths.allowed_roots)],
            ],
        )
        resolved_agent.before_tool_callback = make_t2_before_tool_callback(approval_manager=manager)
        resolved_agent.before_model_callback = make_guardrail_before_model_callback()
        resolved_agent.after_model_callback = make_secret_scrubber_after_model_callback()

    runner = Runner(
        app_name=cfg.app.name,
        agent=resolved_agent,
        session_service=InMemorySessionService(),
        auto_create_session=True,
    )

    stt_holder: list[Any] = []

    def _transcribe_attachment(raw_bytes: bytes) -> str:
        import io

        import av
        import numpy as np

        from pixel.voice.stt import FasterWhisperSTT

        if not stt_holder:
            stt_holder.append(
                FasterWhisperSTT(
                    model_size=cfg.voice.stt_model,
                    device=cfg.voice.stt_device,
                    compute_type=cfg.voice.stt_compute_type,
                )
            )
        resampler = av.AudioResampler(format="flt", layout="mono", rate=16_000)
        chunks: list[np.ndarray] = []
        with av.open(io.BytesIO(raw_bytes)) as container:
            for frame in container.decode(audio=0):
                for out in resampler.resample(frame):
                    chunks.append(out.to_ndarray().reshape(-1))
        if not chunks:
            return ""
        samples = np.concatenate(chunks).astype(np.float32)
        return stt_holder[0].transcribe(samples, sample_rate=16_000)

    @asynccontextmanager
    async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
        relay_url = (cfg.relay.url or os.environ.get("RELAY_URL", "")).strip()
        relay_dev_id = (cfg.relay.device_id or os.environ.get("RELAY_DEVICE_ID", "")).strip()
        relay_dev_key = (cfg.relay.device_key or os.environ.get("RELAY_DEVICE_KEY", "")).strip()
        relay_task: asyncio.Task[None] | None = None
        relay_client: RelayClient | None = None
        relay_handler: RelayJobHandler | None = None

        if (
            relay_url
            and relay_dev_id
            and relay_dev_key
            and (cfg.relay.enabled or os.environ.get("RELAY_DEVICE_ID"))
        ):
            relay_client = RelayClient(
                base_url=relay_url,
                device_id=relay_dev_id,
                device_key=relay_dev_key,
                on_job=lambda j: relay_handler_holder["handler"].handle_job(j),  # type: ignore[arg-type]
                on_approval_response=lambda m: relay_handler_holder[
                    "handler"
                ].handle_approval_response(m),  # type: ignore[arg-type]
                heartbeat_interval_seconds=cfg.relay.heartbeat_interval_seconds,
                reconnect_base_seconds=cfg.relay.reconnect_base_seconds,
                reconnect_max_seconds=cfg.relay.reconnect_max_seconds,
            )

            relay_handler = RelayJobHandler(
                relay_client=relay_client,
                runner=runner,
                approval_manager=manager,
                state_db_path=cfg.relay.state_db_path,
                stt=_transcribe_attachment,
                e2e_key=(cfg.relay.e2e_key or os.environ.get("RELAY_E2E_KEY", "")).strip(),
            )
            relay_handler_holder["handler"] = relay_handler
            relay_task = asyncio.create_task(relay_client.run_forever())

        try:
            yield
        finally:
            if relay_client is not None:
                relay_client.stop()
            if relay_task is not None:
                relay_task.cancel()
                with contextlib.suppress(asyncio.CancelledError):
                    await relay_task
            if relay_handler is not None:
                relay_handler.close()

    app = FastAPI(title=f"{cfg.app.name} gateway", version="0.1.0", lifespan=lifespan)
    app.state.approval_manager = manager

    @app.get("/health")
    async def health() -> dict[str, str]:
        return {"status": "ok", "app": cfg.app.name}

    dist_dir = resolved_web_dir / "dist"
    if (dist_dir / "assets").is_dir():
        app.mount("/assets", StaticFiles(directory=str(dist_dir / "assets")), name="web-assets")

    @app.get("/", response_class=HTMLResponse)
    async def index() -> HTMLResponse:
        for candidate in (
            dist_dir / "app.html",
            dist_dir / "index.html",
            resolved_web_dir / "index.html",
        ):
            if candidate.is_file():
                return HTMLResponse(candidate.read_text(encoding="utf-8"))
        return HTMLResponse("<h1>Pixel Gateway</h1>", status_code=200)

    def _check_local_token(request: Request) -> None:
        expected_token = os.environ.get("PIXEL_LOCAL_TOKEN")
        if expected_token:
            provided = request.headers.get("x-pixel-token", "")
            if not provided:
                auth = request.headers.get("authorization", "")
                if auth.lower().startswith("bearer "):
                    provided = auth.split(" ", 1)[1].strip()
            if not provided or not hmac.compare_digest(provided, expected_token):
                raise HTTPException(status_code=401, detail="Invalid local token")

    @app.get("/local/phone-history")
    async def local_phone_history(request: Request) -> dict[str, Any]:
        _check_local_token(request)
        rh = relay_handler_holder.get("handler")
        rc = rh.relay_client if rh is not None else None
        if rc is None:
            return {"jobs": []}
        try:
            tok = await rc.fetch_token()
            async with rc._http_client() as client:
                resp = await client.get(
                    "/jobs",
                    headers={"Authorization": f"Bearer {tok}"},
                )
                resp.raise_for_status()
                raw_jobs = resp.json().get("jobs", [])
        except Exception as exc:
            return {"jobs": [], "error": str(exc)}

        from .e2ee import decrypt_text

        e2e_key = (cfg.relay.e2e_key or os.environ.get("RELAY_E2E_KEY", "")).strip()
        out: list[dict[str, Any]] = []
        for j in raw_jobs:
            item = dict(j)
            if e2e_key:
                with contextlib.suppress(Exception):
                    if item.get("text"):
                        item["text"] = decrypt_text(str(item["text"]), e2e_key)
                    if item.get("result"):
                        item["result"] = decrypt_text(str(item["result"]), e2e_key)
            out.append(item)
        return {"jobs": out}

    @app.get("/local/voice-history")
    async def local_voice_history(request: Request) -> dict[str, Any]:
        _check_local_token(request)
        path = Path("~/.pixel/voice_overlay_history.json").expanduser()
        if not path.is_file():
            return {"history": []}
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            return {"history": data if isinstance(data, list) else []}
        except Exception:
            return {"history": []}

    app.state.games: dict[str, Any] = {}

    def _get_game(game_name: str) -> Any:
        key = GAME_ALIASES.get(game_name.strip().lower())
        if key is None:
            raise HTTPException(status_code=404, detail=f"Unknown game: {game_name}")
        if key not in app.state.games:
            app.state.games[key] = make_game(key)
        return app.state.games[key]

    @app.get("/local/games/{game_name}")
    async def local_game_state(game_name: str, request: Request) -> dict[str, Any]:
        _check_local_token(request)
        return _get_game(game_name).state()

    @app.post("/local/games/{game_name}/move")
    async def local_game_move(game_name: str, request: Request) -> dict[str, Any]:
        _check_local_token(request)
        body = await request.json()
        move = str((body or {}).get("move", ""))
        g = _get_game(game_name)
        res = g.step(move)
        if not res["ok"] or res.get("over") or isinstance(g, RockPaperScissorsGame):
            return res
        return g.auto_reply()

    @app.post("/local/games/{game_name}/reset")
    async def local_game_reset(game_name: str, request: Request) -> dict[str, Any]:
        _check_local_token(request)
        key = GAME_ALIASES.get(game_name.strip().lower())
        if key is None:
            raise HTTPException(status_code=404, detail=f"Unknown game: {game_name}")
        app.state.games[key] = make_game(key)
        return app.state.games[key].state()

    @app.post("/local/upload")
    async def local_upload(
        request: Request,
        kind: str = Query("photo"),
        filename: str = Query("upload.bin"),
    ) -> dict[str, str]:
        _check_local_token(request)
        raw = await request.body()
        if not raw:
            raise HTTPException(status_code=400, detail="Empty upload")
        if kind == "photo":
            saved = save_inbox_attachment(filename, raw)
            return {"saved_name": saved.name}
        if kind == "audio":
            transcript = (await asyncio.to_thread(_transcribe_attachment, raw)).strip()
            return {"transcript": transcript}
        raise HTTPException(status_code=400, detail=f"Unsupported upload kind: {kind}")

    @app.websocket("/ws/session")
    async def ws_session(websocket: WebSocket) -> None:
        expected_token = os.environ.get("PIXEL_LOCAL_TOKEN")
        if expected_token:
            provided = websocket.query_params.get("token", "")
            if not provided:
                auth = websocket.headers.get("authorization", "")
                if auth.lower().startswith("bearer "):
                    provided = auth.split(" ", 1)[1].strip()
            if not provided or not hmac.compare_digest(provided, expected_token):
                await websocket.close(code=4001, reason="Invalid local token")
                return

        await websocket.accept()
        active_ws.add(websocket)
        default_session_id = f"ws-{uuid.uuid4().hex[:8]}"
        active_turn: asyncio.Task[None] | None = None

        async def _run_turn(text: str, session_id: str) -> None:
            message = types.Content(role="user", parts=[types.Part(text=text)])
            try:
                async for event in runner.run_async(
                    user_id="local-user",
                    session_id=session_id,
                    new_message=message,
                ):
                    for frame in _event_to_frames(event):
                        await websocket.send_json(frame)
                await websocket.send_json({"type": "done", "session_id": session_id})
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                await websocket.send_json({"type": "error", "error": str(exc)})

        try:
            while True:
                raw = await websocket.receive_text()
                try:
                    payload = json.loads(raw)
                except json.JSONDecodeError:
                    await websocket.send_json({"type": "error", "error": "Invalid JSON payload"})
                    continue

                if not isinstance(payload, dict):
                    await websocket.send_json({"type": "error", "error": "Expected JSON object"})
                    continue

                msg_type = str(payload.get("type") or "message")
                if msg_type == "cancel":
                    if active_turn is not None and not active_turn.done():
                        active_turn.cancel()
                        with contextlib.suppress(asyncio.CancelledError):
                            await active_turn
                    await websocket.send_json(
                        {"type": "cancelled", "session_id": default_session_id}
                    )
                    continue

                if msg_type == "approval_response":
                    req_id = str(payload.get("request_id") or "")
                    reply = str(payload.get("reply") or "")
                    try:
                        accepted = manager.submit_response(req_id, reply)
                    except ValueError as exc:
                        await websocket.send_json({"type": "error", "error": str(exc)})
                        continue
                    await websocket.send_json(
                        {"type": "approval_ack", "request_id": req_id, "ok": accepted}
                    )
                    continue

                text = str(payload.get("text") or "").strip()
                if not text:
                    await websocket.send_json({"type": "error", "error": "Empty message text"})
                    continue

                session_id = str(payload.get("session_id") or default_session_id)
                if active_turn is not None and not active_turn.done():
                    await active_turn
                active_turn = asyncio.create_task(_run_turn(text, session_id))
        except WebSocketDisconnect:
            active_ws.discard(websocket)
            if active_turn is not None and not active_turn.done():
                active_turn.cancel()
                with contextlib.suppress(asyncio.CancelledError):
                    await active_turn
        finally:
            active_ws.discard(websocket)

    return app


def _event_to_frames(event: Any) -> list[dict[str, Any]]:
    frames: list[dict[str, Any]] = []
    if not event.content or not event.content.parts:
        return frames
    for part in event.content.parts:
        if part.function_call is not None:
            frames.append({"type": "tool_call", "name": part.function_call.name})
        elif part.function_response is not None:
            frames.append({"type": "tool_result", "name": part.function_response.name})
        elif part.text:
            frames.append({"type": "text", "text": part.text})
    return frames


def run_gateway(config: PixelConfig | None = None, *, port: int = 8000) -> None:
    """Run the Pixel Gateway server bound strictly to `cfg.app.host` (`127.0.0.1`)."""
    cfg = config if config is not None else load_config()
    if cfg.app.host not in ("127.0.0.1", "localhost", "::1"):
        raise ValueError(f"Gateway must bind to loopback only, got {cfg.app.host!r}")
    uvicorn.run(create_app(config=cfg), host=cfg.app.host, port=port)


if __name__ == "__main__":
    from dotenv import load_dotenv

    load_dotenv()
    run_gateway(port=int(os.environ.get("PIXEL_GATEWAY_PORT", "8000")))
