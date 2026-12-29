"""Standalone always-on voice overlay: wake word + speaker verification + floating UI."""

from __future__ import annotations

import asyncio
import json
import os
import threading
import time
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

import uvicorn
import websockets
from dotenv import load_dotenv
from fastapi import FastAPI, WebSocket, WebSocketDisconnect
from fastapi.responses import HTMLResponse

from pixel.config import load_config

OVERLAY_HTML = r"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8" />
<meta name="viewport" content="width=device-width,initial-scale=1" />
<title>Pixel Voice Overlay</title>
<style>
  * { box-sizing: border-box; user-select: none; }
  html, body {
    margin: 0; height: 100%; background: transparent; overflow: hidden;
    font-family: "Space Grotesk", system-ui, -apple-system, sans-serif; color: #FFFFFF;
    font-variant-numeric: tabular-nums;
  }
  .notch {
    height: 100%; display: flex; flex-direction: column;
    padding: 6px 12px; border-radius: 0 0 16px 16px; background: #141414;
    border: 1px solid rgba(255,255,255,0.12); border-top: 0;
    box-shadow: 0 10px 28px rgba(0,0,0,0.45);
  }
  .top {
    display: flex; align-items: center; gap: 8px; height: 26px; flex-shrink: 0;
    -webkit-app-region: drag;
  }
  .dot { width: 8px; height: 8px; border-radius: 50%; background: #A8A8A6; flex-shrink: 0; }
  .dot.LISTENING { background: #F26A1B; box-shadow: 0 0 8px #F26A1B; }
  .dot.THINKING, .dot.SPEAKING { background: #F5B742; box-shadow: 0 0 8px #F5B742; }
  .dot.MUTED { background: #D93B1F; }
  .bars {
    height: 18px; display: flex; align-items: center; gap: 2.5px; flex-shrink: 0;
  }
  .bar {
    width: 3px; height: 5px; border-radius: 999px;
    background: linear-gradient(to top, #F26A1B, #F5B742);
  }
  .bars.active .bar { animation: bounce 0.7s infinite ease-in-out; }
  .bars.active .bar:nth-child(2n) { animation-delay: 0.15s; }
  .bars.active .bar:nth-child(3n) { animation-delay: 0.3s; }
  @keyframes bounce { 0%,100% { height: 5px; } 50% { height: 16px; } }
  .preview {
    flex: 1; min-width: 0; font-size: 12px; color: #E4E4E2;
    white-space: nowrap; overflow: hidden; text-overflow: ellipsis;
  }
  .actions { display: flex; gap: 4px; flex-shrink: 0; -webkit-app-region: no-drag; }
  button {
    border: 0; border-radius: 999px; padding: 3px 8px; font-size: 11px;
    font-weight: 600; cursor: pointer; background: rgba(255,255,255,0.12); color: #fff;
  }
  button.active { background: #D93B1F; }
  .drawer {
    display: none; flex: 1; min-height: 0; margin-top: 8px; padding-top: 8px;
    border-top: 1px solid rgba(255,255,255,0.1);
    flex-direction: column; gap: 8px;
  }
  .drawer-body { flex: 1; min-height: 0; overflow-y: auto; scrollbar-width: none; }
  .drawer-body::-webkit-scrollbar { display: none; }
  .drawer-foot {
    display: flex; justify-content: flex-end; gap: 6px; padding-top: 6px;
    border-top: 1px solid rgba(255,255,255,0.08); flex-shrink: 0;
  }
  .notch.expanded .drawer { display: flex; }
  .caption {
    font-size: 13px; line-height: 1.5; color: #E4E4E2;
    overflow-wrap: anywhere;
  }
  .caption p { margin: 0 0 4px; }
  .caption p:last-child { margin-bottom: 0; }
  .caption h3, .caption h4 { margin: 4px 0 2px; color: #FFFFFF; font-size: 13px; }
  .caption ul { margin: 2px 0; padding-left: 16px; }
  .caption li { margin: 1px 0; }
  .caption code {
    font-family: ui-monospace, Menlo, monospace; font-size: 12px;
    background: rgba(255,255,255,0.12); padding: 1px 4px; border-radius: 4px;
  }
  .caption .math {
    font-family: Georgia, "Times New Roman", serif; font-style: italic; padding: 0 2px;
  }
  .caption .math sup, .caption .math sub { font-style: normal; font-size: 0.75em; }
  .caption pre {
    margin: 6px 0; padding: 8px; border-radius: 8px; background: #0B0B0B;
    overflow-x: auto; font-size: 12px;
  }
  .history { display: none; flex-direction: column; gap: 6px; }
  .notch.show-history .caption { display: none; }
  .notch.show-history .history { display: flex; }
  .h-item { font-size: 12px; line-height: 1.4; color: #E4E4E2; overflow-wrap: anywhere; }
  .h-item strong { color: #F5B742; font-weight: 600; margin-right: 4px; }
  .h-item.user strong { color: #F26A1B; }
  .approval-box {
    display: none; margin-top: 8px; padding: 8px 10px; border-radius: 10px;
    background: rgba(217, 59, 31, 0.16); border: 1px solid #D93B1F;
    flex-direction: column; gap: 6px;
  }
  .approval-box.show { display: flex; }
  .approval-title { font-size: 12px; font-weight: 700; color: #FFFFFF; }
  .approval-detail { font-size: 11px; color: #E4E4E2; overflow-wrap: anywhere; }
  .approval-btns { display: flex; gap: 6px; }
  .approval-btns .btn-ok { background: #F26A1B; color: #141414; }
  .approval-btns .btn-no { background: #D93B1F; color: #FFFFFF; }
</style>
</head>
<body>
  <div id="notch" class="notch">
    <div class="top">
      <span id="dot" class="dot"></span>
      <div id="bars" class="bars">
        <span class="bar"></span><span class="bar"></span><span class="bar"></span>
        <span class="bar"></span>
      </div>
      <div id="preview" class="preview">Say "Hey Pixel"</div>
      <div class="actions">
        <button id="stopBtn" type="button" class="active" style="display:none">Stop</button>
        <button id="dropBtn" type="button" title="Expand / collapse">▾</button>
      </div>
    </div>
    <div class="drawer">
      <div class="drawer-body">
        <div id="caption" class="caption">Say "Hey Pixel" to start</div>
        <div id="approvalBox" class="approval-box">
          <div id="aprTitle" class="approval-title"></div>
          <div id="aprDetail" class="approval-detail"></div>
          <div class="approval-btns">
            <button id="aprYes" type="button" class="btn-ok">Approve</button>
            <button id="aprNo" type="button" class="btn-no">Deny</button>
          </div>
        </div>
        <div id="history" class="history"></div>
      </div>
      <div class="drawer-foot">
        <button id="histBtn" type="button">History</button>
        <button id="clearBtn" type="button">Clear</button>
        <button id="muteBtn" type="button">Mute</button>
        <button id="closeBtn" type="button">Close</button>
      </div>
    </div>
  </div>
<script>
  const notch = document.getElementById("notch");
  const dot = document.getElementById("dot");
  const bars = document.getElementById("bars");
  const preview = document.getElementById("preview");
  const cap = document.getElementById("caption");
  const histEl = document.getElementById("history");
  const aprBox = document.getElementById("approvalBox");
  const aprTitle = document.getElementById("aprTitle");
  const aprDetail = document.getElementById("aprDetail");
  const aprYes = document.getElementById("aprYes");
  const aprNo = document.getElementById("aprNo");
  let activeAprId = null;
  const dropBtn = document.getElementById("dropBtn");
  const stopBtn = document.getElementById("stopBtn");
  const histBtn = document.getElementById("histBtn");
  const clearBtn = document.getElementById("clearBtn");
  const muteBtn = document.getElementById("muteBtn");
  const closeBtn = document.getElementById("closeBtn");
  let ws;
  function setExpanded(open) {
    notch.classList.toggle("expanded", open);
    dropBtn.textContent = open ? "▴" : "▾";
    if (window.overlayWin?.setOpen) {
      window.overlayWin.setOpen(open);
    } else {
      try { window.resizeTo(340, open ? 260 : 40); } catch {}
    }
  }
  function formatMath(raw) {
    const map = {
      "\\log": "log", "\\ln": "ln", "\\cdot": "·", "\\times": "×", "\\div": "÷",
      "\\pm": "±", "\\le": "≤", "\\leq": "≤", "\\ge": "≥", "\\geq": "≥",
      "\\neq": "≠", "\\approx": "≈", "\\infty": "∞", "\\to": "→",
      "\\sum": "∑", "\\prod": "∏", "\\sqrt": "√", "\\Theta": "Θ", "\\Omega": "Ω",
      "\\Delta": "Δ", "\\alpha": "α", "\\beta": "β", "\\theta": "θ", "\\pi": "π"
    };
    let s = raw.trim()
      .replace(/\\frac\{([^{}]+)\}\{([^{}]+)\}/g, "($1)/($2)")
      .replace(/\\sqrt\{([^{}]+)\}/g, "√($1)");
    for (const [k, v] of Object.entries(map)) s = s.split(k).join(v);
    return s.replace(/[{}]/g, "");
  }
  function appendMath(parent, expr) {
    const span = document.createElement("span");
    span.className = "math";
    for (const p of formatMath(expr).split(/(\^[A-Za-z0-9()+\-]+|_[A-Za-z0-9()+\-]+)/g)) {
      if (p.startsWith("^")) {
        const el = document.createElement("sup"); el.textContent = p.slice(1); span.appendChild(el);
      } else if (p.startsWith("_")) {
        const el = document.createElement("sub"); el.textContent = p.slice(1); span.appendChild(el);
      } else {
        span.appendChild(document.createTextNode(p));
      }
    }
    parent.appendChild(span);
  }
  function appendInline(parent, text) {
    const parts = text.split(/(`[^`]+`|\$\$[^$]+\$\$|\$[^$\n]+\$|\*\*[^*]+\*\*|\*[^*]+\*)/g);
    for (const p of parts) {
      if (p.startsWith("`") && p.endsWith("`") && p.length >= 2) {
        const c = document.createElement("code");
        c.textContent = p.slice(1, -1);
        parent.appendChild(c);
      } else if (p.startsWith("$$") && p.endsWith("$$") && p.length >= 4) {
        appendMath(parent, p.slice(2, -2));
      } else if (p.startsWith("$") && p.endsWith("$") && p.length >= 2) {
        appendMath(parent, p.slice(1, -1));
      } else if (p.startsWith("**") && p.endsWith("**") && p.length >= 4) {
        const b = document.createElement("strong");
        b.textContent = p.slice(2, -2);
        parent.appendChild(b);
      } else if (p.startsWith("*") && p.endsWith("*") && p.length >= 3) {
        const em = document.createElement("em");
        em.textContent = p.slice(1, -1);
        parent.appendChild(em);
      } else {
        parent.appendChild(document.createTextNode(p));
      }
    }
  }
  function renderCaption(text) {
    cap.innerHTML = "";
    const segs = (text || "").split(/(```[\s\S]*?```)/g);
    for (const seg of segs) {
      if (seg.startsWith("```") && seg.endsWith("```")) {
        const pre = document.createElement("pre");
        const code = seg.slice(3, -3).replace(/^[^\n]*\n/, "");
        pre.textContent = code;
        cap.appendChild(pre);
        continue;
      }
      let ul = null;
      for (const line of seg.split("\n")) {
        const t = line.trim();
        const h = t.match(/^#{1,4}\s+(.+)$/);
        if (h) {
          ul = null;
          const el = document.createElement("h4");
          appendInline(el, h[1]);
          cap.appendChild(el);
        } else if (t.startsWith("- ") || t.startsWith("* ")) {
          if (!ul) { ul = document.createElement("ul"); cap.appendChild(ul); }
          const li = document.createElement("li");
          appendInline(li, t.slice(2));
          ul.appendChild(li);
        } else if (t) {
          ul = null;
          const p = document.createElement("p");
          appendInline(p, line);
          cap.appendChild(p);
        }
      }
    }
  }
  function renderHistory(items) {
    histEl.innerHTML = "";
    if (!items || !items.length) {
      const empty = document.createElement("div");
      empty.className = "h-item";
      empty.textContent = "No voice history yet.";
      histEl.appendChild(empty);
      return;
    }
    for (const it of items.slice(-30)) {
      const row = document.createElement("div");
      row.className = "h-item " + (it.role === "user" ? "user" : "assistant");
      const tag = document.createElement("strong");
      tag.textContent = it.role === "user" ? "You:" : "Pixel:";
      row.appendChild(tag);
      row.appendChild(document.createTextNode(it.text || ""));
      histEl.appendChild(row);
    }
  }
  function connect() {
    ws = new WebSocket(`ws://${location.host}/ws/overlay`);
    ws.onmessage = (ev) => {
      const m = JSON.parse(ev.data);
      const st = m.muted ? "MUTED" : (m.state || "IDLE_WAKE");
      dot.className = "dot " + st;
      const active = !m.muted && (st === "LISTENING" || st === "SPEAKING");
      bars.className = "bars" + (active ? " active" : "");
      stopBtn.style.display = (!m.muted && (st === "THINKING" || st === "SPEAKING")) ? "" : "none";
      muteBtn.textContent = m.muted ? "Unmute" : "Mute";
      muteBtn.className = m.muted ? "active" : "";
      if (m.text) {
        preview.textContent = m.text;
        preview.title = m.text;
        renderCaption(m.text);
      }
      if (Array.isArray(m.history)) renderHistory(m.history);
      if (m.approval && m.approval.request_id) {
        activeAprId = m.approval.request_id;
        aprTitle.textContent = m.approval.title || "Approval required";
        aprDetail.textContent = m.approval.detail || "";
        aprDetail.style.display = m.approval.detail ? "" : "none";
        aprBox.classList.add("show");
        setExpanded(true);
      } else {
        activeAprId = null;
        aprBox.classList.remove("show");
      }
    };
    ws.onclose = () => setTimeout(connect, 1000);
  }
  connect();
  dropBtn.onclick = () => {
    const open = !notch.classList.contains("expanded");
    if (!open) {
      notch.classList.remove("show-history");
      histBtn.className = "";
    }
    setExpanded(open);
  };
  histBtn.onclick = () => {
    const show = notch.classList.toggle("show-history");
    histBtn.className = show ? "active" : "";
    if (show) setExpanded(true);
  };
  clearBtn.onclick = () => fetch("/history", { method: "DELETE" }).catch(() => {});
  stopBtn.onclick = () => ws?.send(JSON.stringify({ action: "cancel" }));
  muteBtn.onclick = () => ws?.send(JSON.stringify({ action: "toggle_mute" }));
  closeBtn.onclick = () => { ws?.send(JSON.stringify({ action: "stop" })); window.close(); };
  function sendApr(reply) {
    if (!activeAprId) return;
    ws?.send(JSON.stringify({ action: "approval", request_id: activeAprId, reply }));
  }
  aprYes.onclick = () => sendApr("approve");
  aprNo.onclick = () => sendApr("deny");
</script>
</body>
</html>
"""


def _format_approval(tool_name: str, args: dict[str, Any] | None = None) -> tuple[str, str]:
    a = args or {}
    if tool_name == "browser_click":
        return f'Click "{a.get("element") or "page element"}"', ""
    if tool_name == "browser_type":
        target = str(a.get("element") or "input field")
        txt = str(a.get("text") or "")
        return f'Type into "{target}"', (f'"{txt}"' if txt else "")
    if tool_name == "browser_fill_form":
        fields = a.get("fields") if isinstance(a.get("fields"), list) else []
        return f"Fill {len(fields) or ''} form field(s)".strip(), ""
    if tool_name == "browser_press_key":
        return f'Press key "{a.get("key") or "key"}"', ""
    if tool_name == "browser_select_option":
        return f'Select in "{a.get("element") or "dropdown"}"', ""
    if tool_name == "shell_exec":
        return "Run shell command", str(a.get("command") or "")
    if tool_name == "fs_delete":
        return "Delete file", str(a.get("path") or "")
    if tool_name == "fs_patch":
        return f"Edit {a.get('path') or 'file'}", str(a.get("diff") or "")[:300]
    return f"Approve {tool_name}", ""


def create_gateway_responder(
    gateway_ws_url: str,
    token: str = "",
    on_step: Any = None,
    on_approval: Any = None,
):
    """Send voice transcripts to the running Desktop gateway (`WS /ws/session`)."""

    async def _respond(text: str) -> str:
        url = f"{gateway_ws_url}?token={token}" if token else gateway_ws_url
        async with websockets.connect(url, proxy=None) as ws:
            payload = {"type": "message", "text": text, "session_id": "voice-overlay"}
            await ws.send(json.dumps(payload))
            reply = ""
            while True:
                raw = await asyncio.wait_for(ws.recv(), timeout=120.0)
                frame = json.loads(raw)
                ftype = frame.get("type")
                if ftype == "tool_call":
                    msg = f"Running {frame.get('name', 'tool')}..."
                    print(f"[overlay] {msg}")
                    if on_step is not None:
                        on_step(msg)
                elif ftype == "tool_result":
                    msg = f"Finished {frame.get('name', 'tool')}..."
                    print(f"[overlay] {msg}")
                    if on_step is not None:
                        on_step(msg)
                elif ftype == "approval_request":
                    rid = str(frame.get("request_id", ""))
                    if on_approval is not None and rid:
                        decision = await on_approval(frame)
                        await ws.send(
                            json.dumps(
                                {
                                    "type": "approval_response",
                                    "request_id": rid,
                                    "reply": decision,
                                }
                            )
                        )
                elif ftype == "text" and frame.get("text"):
                    reply = str(frame["text"])
                elif ftype == "done":
                    return reply
                elif ftype == "error":
                    return f"Error: {frame.get('error', 'unknown')}"

    return _respond


DEFAULT_HISTORY_PATH = Path("~/.pixel/voice_overlay_history.json")


def _load_history(path: Path) -> list[dict[str, Any]]:
    target = path.expanduser()
    if not target.is_file():
        return []
    try:
        data = json.loads(target.read_text(encoding="utf-8"))
        return data[-100:] if isinstance(data, list) else []
    except Exception:
        return []


def _save_history(path: Path, items: list[dict[str, Any]]) -> None:
    target = path.expanduser()
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(items[-100:], indent=2), encoding="utf-8")


def create_overlay_app(history_path: Path = DEFAULT_HISTORY_PATH) -> FastAPI:
    """Create the lightweight local UI server for the standalone Voice Overlay."""
    clients: set[WebSocket] = set()
    history = _load_history(history_path)
    state: dict[str, Any] = {
        "state": "IDLE_WAKE",
        "text": 'Say "Hey Pixel" to start...',
        "muted": False,
        "history": history,
    }
    stop_flag = threading.Event()
    cancel_flag = threading.Event()
    loop_ref: list[asyncio.AbstractEventLoop] = []
    pending_approvals: dict[str, asyncio.Future[str]] = {}

    @asynccontextmanager
    async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
        loop_ref.append(asyncio.get_running_loop())
        yield

    app = FastAPI(title="Pixel Voice Overlay", lifespan=lifespan)

    async def _broadcast() -> None:
        dead: list[WebSocket] = []
        for ws in list(clients):
            try:
                await ws.send_json(state)
            except Exception:
                dead.append(ws)
        for ws in dead:
            clients.discard(ws)

    def push_update(
        *,
        new_state: str | None = None,
        text: str | None = None,
        role: str | None = None,
    ) -> None:
        if new_state is not None:
            state["state"] = new_state
        if text is not None:
            state["text"] = text
            if role in ("user", "assistant") and text.strip():
                history.append({"role": role, "text": text, "ts": time.time()})
                if len(history) > 100:
                    del history[:-100]
                _save_history(history_path, history)
        if loop_ref:
            asyncio.run_coroutine_threadsafe(_broadcast(), loop_ref[0])

    async def request_approval(frame: dict[str, Any]) -> str:
        rid = str(frame.get("request_id", ""))
        if not rid or not loop_ref:
            return "deny"
        title, detail = _format_approval(str(frame.get("tool_name", "")), frame.get("args"))
        fut: asyncio.Future[str] = loop_ref[0].create_future()
        pending_approvals[rid] = fut
        state["approval"] = {"request_id": rid, "title": title, "detail": detail}
        asyncio.run_coroutine_threadsafe(_broadcast(), loop_ref[0])
        try:
            return await asyncio.wait_for(asyncio.shield(fut), timeout=60.0)
        except TimeoutError:
            return "deny"
        finally:
            pending_approvals.pop(rid, None)
            state["approval"] = None
            asyncio.run_coroutine_threadsafe(_broadcast(), loop_ref[0])

    @app.get("/", response_class=HTMLResponse)
    async def index() -> HTMLResponse:
        return HTMLResponse(OVERLAY_HTML)

    @app.get("/history")
    async def get_history() -> dict[str, Any]:
        return {"history": history}

    @app.delete("/history")
    async def clear_history() -> dict[str, Any]:
        history.clear()
        _save_history(history_path, history)
        await _broadcast()
        return {"cleared": True}

    @app.websocket("/ws/overlay")
    async def ws_overlay(ws: WebSocket) -> None:
        await ws.accept()
        clients.add(ws)
        await ws.send_json(state)
        try:
            while True:
                raw = await ws.receive_text()
                msg = json.loads(raw)
                action = msg.get("action")
                if action == "toggle_mute":
                    state["muted"] = not state["muted"]
                    await _broadcast()
                elif action == "cancel":
                    cancel_flag.set()
                    if app.state.on_cancel is not None:
                        app.state.on_cancel()
                    push_update(new_state="IDLE_WAKE", text="Cancelled.")
                elif action == "approval":
                    rid = str(msg.get("request_id", ""))
                    reply = str(msg.get("reply", "deny"))
                    fut = pending_approvals.get(rid)
                    if fut is not None and not fut.done() and loop_ref:
                        loop_ref[0].call_soon_threadsafe(fut.set_result, reply)
                elif action == "stop":
                    stop_flag.set()
        except WebSocketDisconnect:
            clients.discard(ws)

    app.state.push_update = push_update
    app.state.overlay_state = state
    app.state.stop_flag = stop_flag
    app.state.cancel_flag = cancel_flag
    app.state.on_cancel = None
    app.state.request_approval = request_approval
    return app


def _run_voice_thread(app: FastAPI) -> None:
    from pixel.voice.aec import NlmsEchoCanceller, PlaybackReferenceBuffer
    from pixel.voice.anc import SpectralNoiseSuppressor
    from pixel.voice.audio import SoundDeviceInput, SoundDeviceOutput
    from pixel.voice.bargein import BargeInController
    from pixel.voice.loop import VoiceLoop, create_orchestrator_responder
    from pixel.voice.playback import PlaybackController
    from pixel.voice.speaker import SpeakerVerifier
    from pixel.voice.stt import FasterWhisperSTT
    from pixel.voice.tts import KokoroTTS
    from pixel.voice.vad import Endpointer, EnergyVad
    from pixel.voice.wakeword import OpenWakeWordDetector, WakeWordListener

    cfg = load_config()
    sr = cfg.voice.sample_rate
    wake_det = OpenWakeWordDetector(cfg.voice.wakeword_model)
    wake = WakeWordListener(
        wake_det,
        threshold=cfg.voice.wakeword_threshold,
        cooldown_ms=cfg.voice.wakeword_cooldown_ms,
    )
    vad = EnergyVad(threshold_rms=0.006)
    endpointer = Endpointer(
        vad,
        sample_rate=sr,
        threshold=cfg.voice.vad_threshold,
        min_speech_ms=cfg.voice.min_speech_ms,
        silence_ms=cfg.voice.silence_ms,
        max_utterance_ms=cfg.voice.max_utterance_ms,
    )
    stt = FasterWhisperSTT(
        model_size=cfg.voice.stt_model,
        device=cfg.voice.stt_device,
        compute_type=cfg.voice.stt_compute_type,
    )
    tts = KokoroTTS()
    tts._ensure_loaded()
    verifier = None
    sp_path = Path(cfg.voice.speaker_embedding_path).expanduser()
    if sp_path.is_file():
        verifier = SpeakerVerifier.from_file(sp_path, threshold=cfg.voice.speaker_verify_threshold)

    ref_buf = PlaybackReferenceBuffer(target_sample_rate=sr)
    anc = SpectralNoiseSuppressor()
    aec = NlmsEchoCanceller(taps=cfg.voice.aec_taps, mu=cfg.voice.aec_mu)
    out = SoundDeviceOutput(sample_rate=tts.sample_rate)

    gw_url = os.environ.get("PIXEL_GATEWAY_WS_URL", "ws://127.0.0.1:8000/ws/session")
    tok_file = Path("~/.pixel/local_token").expanduser()
    gw_token = (
        tok_file.read_text(encoding="utf-8").strip()
        if tok_file.is_file()
        else os.environ.get("PIXEL_LOCAL_TOKEN", "")
    )
    fallback_resp = create_orchestrator_responder()
    gw_resp = create_gateway_responder(
        gw_url,
        gw_token,
        on_step=lambda msg: app.state.push_update(new_state="THINKING", text=msg),
        on_approval=app.state.request_approval,
    )

    async def _responder(text: str) -> str:
        app.state.cancel_flag.clear()
        print(f"[overlay] user -> {text!r}")
        app.state.push_update(new_state="THINKING", text=f"Thinking: {text}")
        coro = gw_resp(text)
        task = asyncio.create_task(coro)
        while not task.done():
            if app.state.cancel_flag.is_set():
                task.cancel()
                try:
                    await task
                except asyncio.CancelledError:
                    pass
                return ""
            await asyncio.sleep(0.1)
        try:
            ans = await task
        except Exception as exc:
            if app.state.cancel_flag.is_set():
                return ""
            print(f"[overlay] gateway fallback ({exc!r}); running local orchestrator...")
            app.state.push_update(new_state="THINKING", text="Running local agent...")
            fb_task = asyncio.create_task(fallback_resp(text))
            while not fb_task.done():
                if app.state.cancel_flag.is_set():
                    fb_task.cancel()
                    try:
                        await fb_task
                    except asyncio.CancelledError:
                        pass
                    return ""
                await asyncio.sleep(0.1)
            ans = await fb_task
        print(f"[overlay] reply -> {ans[:120]!r}")
        return ans

    def _on_caption(user_text: str, assistant_text: str) -> None:
        app.state.push_update(new_state="THINKING", text=user_text, role="user")
        app.state.push_update(new_state=loop.state, text=assistant_text, role="assistant")

    with PlaybackController(out, reference_buffer=ref_buf) as playback:
        barge_in = (
            BargeInController(
                vad=vad,
                verifier=verifier,
                playback=playback,
                sample_rate=sr,
                min_speech_ms=cfg.voice.barge_in_min_speech_ms,
            )
            if verifier is not None
            else None
        )
        loop = VoiceLoop(
            wake_listener=wake,
            endpointer=endpointer,
            stt=stt,
            responder=_responder,
            tts=tts,
            playback=playback,
            anc=anc,
            aec=aec,
            aec_reference=ref_buf,
            barge_in=barge_in,
            sample_rate=sr,
            on_caption=_on_caption,
            on_wake=lambda: app.state.push_update(new_state="LISTENING", text="Listening..."),
        )

        def _cancel_playback() -> None:
            playback.stop_and_flush()
            loop.state = "IDLE_WAKE"

        app.state.on_cancel = _cancel_playback
        with SoundDeviceInput(sample_rate=sr, frame_ms=cfg.voice.frame_ms) as mic:
            while not app.state.stop_flag.is_set():
                frame = mic.read(timeout=0.2)
                if frame is None or app.state.overlay_state["muted"]:
                    continue
                loop.process_frame(frame)
                if loop.state != app.state.overlay_state["state"]:
                    app.state.push_update(new_state=loop.state)


def main() -> None:
    load_dotenv()
    app = create_overlay_app()
    t = threading.Thread(target=_run_voice_thread, args=(app,), daemon=True)
    t.start()
    port = int(os.environ.get("PIXEL_OVERLAY_PORT", "8010"))
    uvicorn.run(app, host="127.0.0.1", port=port, log_level="warning")


if __name__ == "__main__":
    main()
