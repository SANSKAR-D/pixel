"""Gateway v0: FastAPI app serving `WS /ws/session` and minimal chat web UI."""

from __future__ import annotations

import json
import uuid
from pathlib import Path
from typing import Any

import uvicorn
from fastapi import FastAPI, WebSocket, WebSocketDisconnect
from fastapi.responses import HTMLResponse
from google.adk.agents import LlmAgent
from google.adk.runners import Runner
from google.adk.sessions import InMemorySessionService
from google.genai import types

from pixel.agents.orchestrator import create_orchestrator
from pixel.config import PixelConfig, load_config

DEFAULT_WEB_DIR = Path(__file__).resolve().parents[3] / "clients" / "web"


def create_app(
    config: PixelConfig | None = None,
    *,
    agent: LlmAgent | None = None,
    web_dir: Path | None = None,
) -> FastAPI:
    """Create the Pixel Gateway v0 FastAPI application."""
    cfg = config if config is not None else load_config()
    resolved_agent = agent if agent is not None else create_orchestrator(config=cfg)
    resolved_web_dir = web_dir if web_dir is not None else DEFAULT_WEB_DIR
    runner = Runner(
        app_name=cfg.app.name,
        agent=resolved_agent,
        session_service=InMemorySessionService(),
        auto_create_session=True,
    )

    app = FastAPI(title=f"{cfg.app.name} gateway", version="0.1.0")

    @app.get("/health")
    async def health() -> dict[str, str]:
        return {"status": "ok", "app": cfg.app.name}

    @app.get("/", response_class=HTMLResponse)
    async def index() -> HTMLResponse:
        index_file = resolved_web_dir / "index.html"
        if not index_file.is_file():
            return HTMLResponse("<h1>Pixel Gateway</h1>", status_code=200)
        return HTMLResponse(index_file.read_text(encoding="utf-8"))

    @app.websocket("/ws/session")
    async def ws_session(websocket: WebSocket) -> None:
        await websocket.accept()
        default_session_id = f"ws-{uuid.uuid4().hex[:8]}"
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

                text = str(payload.get("text") or "").strip()
                if not text:
                    await websocket.send_json({"type": "error", "error": "Empty message text"})
                    continue

                session_id = str(payload.get("session_id") or default_session_id)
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
        except WebSocketDisconnect:
            return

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
