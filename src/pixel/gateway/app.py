"""Gateway v0: FastAPI app serving `WS /ws/session`, minimal chat UI, and HITL approval."""

from __future__ import annotations

import asyncio
import contextlib
import hmac
import json
import os
import uuid
from pathlib import Path
from typing import Any

import uvicorn
from fastapi import FastAPI, WebSocket, WebSocketDisconnect
from fastapi.responses import HTMLResponse
from fastapi.staticfiles import StaticFiles
from google.adk.agents import LlmAgent
from google.adk.runners import Runner
from google.adk.sessions import InMemorySessionService
from google.adk.tools import FunctionTool
from google.genai import types

from pixel.agents.coder import create_coder_tool
from pixel.agents.device import create_device_tool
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

    async def _broadcast_approval(req: ApprovalRequest) -> None:
        frame = {
            "type": "approval_request",
            "request_id": req.request_id,
            "tool_name": req.tool_name,
            "args": req.args,
            "tier": req.tier,
        }
        for ws in list(active_ws):
            with contextlib.suppress(Exception):
                await ws.send_json(frame)

    manager = (
        approval_manager
        if approval_manager is not None
        else ApprovalManager(prompt_callback=_broadcast_approval)
    )
    if agent is not None:
        resolved_agent = agent
    else:
        resolved_agent = create_orchestrator(
            config=cfg,
            tools=[
                create_research_tool(config=cfg),
                create_coder_tool(config=cfg, approval_manager=manager),
                create_memory_tool(config=cfg),
                create_device_tool(config=cfg),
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

    app = FastAPI(title=f"{cfg.app.name} gateway", version="0.1.0")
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
