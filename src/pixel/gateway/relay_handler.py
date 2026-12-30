"""Idempotent relay job handler with ADK session mapping & HITL streaming (P6-10, P6-11)."""

from __future__ import annotations

import asyncio
import sqlite3
import threading
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

from google.adk.agents import LlmAgent
from google.adk.runners import Runner
from google.adk.sessions import InMemorySessionService
from google.genai import types

from pixel.hitl import ApprovalManager, ApprovalRequest
from pixel.tools.inbox import save_inbox_attachment

from .e2ee import decrypt_bytes, decrypt_text, encrypt_text
from .relay_client import RelayClient


def _extract_event_frames(event: Any) -> list[dict[str, Any]]:
    frames: list[dict[str, Any]] = []
    content = getattr(event, "content", None)
    parts = getattr(content, "parts", None) if content is not None else None
    if not parts:
        return frames
    for part in parts:
        if getattr(part, "function_call", None) is not None:
            frames.append({"type": "tool_call", "name": part.function_call.name})
        elif getattr(part, "function_response", None) is not None:
            frames.append({"type": "tool_result", "name": part.function_response.name})
        elif getattr(part, "text", None):
            frames.append({"type": "text", "text": part.text})
    return frames


class RelayJobHandler:
    """Executes relay jobs idempotently in mapped ADK sessions and streams events back."""

    def __init__(
        self,
        *,
        relay_client: RelayClient,
        agent: LlmAgent | None = None,
        runner: Any = None,
        approval_manager: ApprovalManager | None = None,
        state_db_path: str | Path = ":memory:",
        app_name: str = "pixel",
        stt: Callable[[bytes], str] | None = None,
        e2e_key: str = "",
    ) -> None:
        self.relay_client = relay_client
        self.approval_manager = approval_manager
        self.stt = stt
        self.e2e_key = e2e_key
        self._active_job_id: str | None = None

        if runner is not None:
            self._runner = runner
        else:
            if agent is None:
                from pixel.agents.agent import root_agent

                target_agent = root_agent
            else:
                target_agent = agent
            self._runner = Runner(
                app_name=app_name,
                agent=target_agent,
                session_service=InMemorySessionService(),
                auto_create_session=True,
            )

        self._lock = threading.Lock()
        db_target = (
            ":memory:" if state_db_path == ":memory:" else str(Path(state_db_path).expanduser())
        )
        if db_target != ":memory:":
            Path(db_target).parent.mkdir(parents=True, exist_ok=True)
        self._conn = sqlite3.connect(db_target, check_same_thread=False)
        self._conn.execute(
            """
            CREATE TABLE IF NOT EXISTS processed_jobs (
                job_id TEXT PRIMARY KEY,
                device_id TEXT NOT NULL,
                session_id TEXT NOT NULL,
                status TEXT NOT NULL,
                created_at REAL NOT NULL
            )
            """
        )
        self._conn.commit()

    def close(self) -> None:
        with self._lock:
            self._conn.close()

    def session_for_device(self, device_id: str, job_id: str = "") -> str:
        """Return ADK `session_id` for a paired phone device (per-thread if encoded)."""
        if "__" in job_id:
            thread_part = job_id.split("__", 1)[0].strip()
            if thread_part:
                return f"relay-{device_id}-{thread_part}"
        return f"relay-{device_id}"

    def is_job_seen(self, job_id: str) -> bool:
        with self._lock:
            row = self._conn.execute(
                "SELECT 1 FROM processed_jobs WHERE job_id = ?",
                (job_id,),
            ).fetchone()
        return row is not None

    def _record_job(self, job_id: str, device_id: str, session_id: str, status: str) -> None:
        with self._lock:
            self._conn.execute(
                """
                INSERT OR REPLACE INTO processed_jobs
                    (job_id, device_id, session_id, status, created_at)
                VALUES (?, ?, ?, ?, ?)
                """,
                (job_id, device_id, session_id, status, time.time()),
            )
            self._conn.commit()

    async def forward_approval_request(self, req: ApprovalRequest) -> None:
        """Forward a T2 approval request to the phone via the relay."""
        job_id = self._active_job_id or "unknown-job"
        await self.relay_client.send_job_event(
            job_id,
            "approval_request",
            {
                "request_id": req.request_id,
                "tool_name": req.tool_name,
                "args": req.args,
                "tier": req.tier,
            },
        )

    async def handle_approval_response(self, msg: dict[str, Any]) -> bool:
        """Deliver a phone `approval_response` to `ApprovalManager`."""
        if self.approval_manager is None:
            return False
        payload = msg.get("payload") if isinstance(msg.get("payload"), dict) else msg
        request_id = str(payload.get("request_id", ""))
        decision = str(payload.get("decision") or payload.get("response") or "deny")
        if not request_id:
            return False
        ok = self.approval_manager.submit_response(request_id, decision)
        print(f"[relay] approval_response {request_id} -> {decision} (ok={ok})")
        return ok

    async def handle_job(self, job: dict[str, Any]) -> bool:
        """Execute `job` idempotently; return `False` if already processed."""
        job_id = str(job["job_id"])
        if self.is_job_seen(job_id):
            print(f"[relay] job {job_id} skipped (already seen)")
            return False

        device_id = str(job.get("device_id", "phone"))
        session_id = self.session_for_device(device_id, job_id)
        self._record_job(job_id, device_id, session_id, "running")
        self._active_job_id = job_id
        print(f"[relay] job {job_id} started")

        try:
            await self.relay_client.send_job_status(job_id, "running")

            text = decrypt_text(str(job.get("text", "")), self.e2e_key).strip()
            audio_ref = job.get("audio_ref")
            photo_ref = job.get("photo_ref")

            if not text and audio_ref and self.stt is not None:
                audio_bytes = decrypt_bytes(
                    await self.relay_client.download_and_ack_blob(str(audio_ref)),
                    self.e2e_key,
                )
                text = (await asyncio.to_thread(self.stt, audio_bytes)).strip()
            if photo_ref:
                photo_bytes = decrypt_bytes(
                    await self.relay_client.download_and_ack_blob(str(photo_ref)),
                    self.e2e_key,
                )
                saved = save_inbox_attachment(f"{photo_ref}.jpg", photo_bytes)
                text = f"{text}\n[photo_received: saved as {saved.name} in inbox]".strip()
            if not text:
                raise ValueError("Job has no text or supported attachment")

            msg = types.Content(role="user", parts=[types.Part(text=text)])
            final_text = ""
            async for event in self._runner.run_async(
                user_id=device_id,
                session_id=session_id,
                new_message=msg,
            ):
                for frame in _extract_event_frames(event):
                    if frame["type"] == "tool_call":
                        print(f"[relay] job {job_id} tool_call: {frame['name']}")
                    await self.relay_client.send_job_event(job_id, "job_event", frame)
                    if frame["type"] == "text":
                        final_text = str(frame["text"])

            self._record_job(job_id, device_id, session_id, "done")
            out_result = encrypt_text(final_text, self.e2e_key) if self.e2e_key else final_text
            await self.relay_client.send_job_status(job_id, "done", result=out_result)
            print(f"[relay] job {job_id} done")
            return True
        except Exception as exc:
            self._record_job(job_id, device_id, session_id, "failed")
            print(f"[relay] job {job_id} failed: {exc!r}")
            await self.relay_client.send_job_status(job_id, "failed", error=str(exc))
            return True
        finally:
            if self._active_job_id == job_id:
                self._active_job_id = None
