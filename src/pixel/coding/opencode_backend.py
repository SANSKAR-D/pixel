"""OpenCode CodingBackend using `opencode serve` HTTP + `/event` SSE."""

from __future__ import annotations

import asyncio
import contextlib
import inspect
import json
import os
import re
import secrets
import shutil
import subprocess
import threading
import time
from collections.abc import AsyncIterator, Awaitable, Callable, Sequence
from pathlib import Path
from typing import Any, Literal

import httpx

from pixel.config import PixelConfig

from .events import CodingEvent, Diff, TaskHandle
from .verify import attach_verification_to_diff
from .workspace import (
    WorktreeInfo,
    apply_worktree,
    create_worktree,
    diff_worktree,
    revert_worktree,
)

PermissionDecision = Literal["once", "always", "reject"]
PermissionHandler = Callable[
    [CodingEvent],
    Awaitable[bool | PermissionDecision] | bool | PermissionDecision,
]

_LISTEN_URL_RE = re.compile(r"http://127\.0\.0\.1:\d+")


def _translate_sse_event(task_id: str, payload: dict[str, Any]) -> list[CodingEvent]:
    """Convert one OpenCode SSE JSON payload into normalized `CodingEvent` items."""
    etype = payload.get("type", "")
    props = payload.get("properties")
    if not isinstance(props, dict):
        props = {}

    if etype == "message.part.updated":
        part = props.get("part")
        if not isinstance(part, dict):
            return []
        ptype = part.get("type")
        if ptype == "text":
            text = props.get("delta") or part.get("text") or ""
            if text:
                return [CodingEvent(type="text", task_id=task_id, text=str(text), raw=payload)]
            return []
        if ptype == "tool":
            state = part.get("state") if isinstance(part.get("state"), dict) else {}
            tool_input = state.get("input") if isinstance(state.get("input"), dict) else {}
            return [
                CodingEvent(
                    type="tool_use",
                    task_id=task_id,
                    tool_name=str(part.get("tool") or ""),
                    tool_args=tool_input,
                    raw=payload,
                )
            ]
        if ptype == "patch":
            files = part.get("files") if isinstance(part.get("files"), list) else []
            return [
                CodingEvent(type="file_changed", task_id=task_id, file_path=str(f), raw=payload)
                for f in files
            ]
        return []

    if etype == "session.diff":
        diffs = props.get("diff") if isinstance(props.get("diff"), list) else []
        events: list[CodingEvent] = []
        for item in diffs:
            if isinstance(item, dict):
                fpath = item.get("file") or item.get("path") or ""
                events.append(
                    CodingEvent(
                        type="file_changed",
                        task_id=task_id,
                        file_path=str(fpath) if fpath else None,
                        raw=payload,
                    )
                )
        return events

    if etype == "permission.asked":
        return [
            CodingEvent(
                type="permission_request",
                task_id=task_id,
                permission_id=str(props.get("id") or ""),
                permission_kind=str(props.get("permission") or props.get("type") or ""),
                raw=payload,
            )
        ]

    if etype == "session.idle":
        return [CodingEvent(type="done", task_id=task_id, raw=payload)]

    if etype == "session.error":
        err = props.get("error") or "opencode session error"
        return [CodingEvent(type="error", task_id=task_id, error=str(err), raw=payload)]

    return []


class OpenCodeBackend:
    """`CodingBackend` implementation backed by a loopback `opencode serve` process."""

    def __init__(
        self,
        *,
        password: str | None = None,
        username: str = "opencode",
        startup_timeout: float = 15.0,
        client: httpx.AsyncClient | None = None,
        base_url: str | None = None,
        process_factory: Callable[..., subprocess.Popen[str]] | None = None,
        use_worktrees: bool = False,
        allowed_roots: Sequence[str | Path] | None = None,
        permission_handler: PermissionHandler | None = None,
        permission_timeout: float = 30.0,
        config: PixelConfig | None = None,
        verify_on_diff: bool = True,
    ) -> None:
        self._password = password or secrets.token_urlsafe(24)
        self._username = username
        self._startup_timeout = startup_timeout
        self._injected_client = client
        self._base_url = base_url
        self._process_factory = process_factory
        self._use_worktrees = use_worktrees
        self._allowed_roots = list(allowed_roots) if allowed_roots is not None else None
        self._permission_handler = permission_handler
        self._permission_timeout = permission_timeout
        self._config = config
        self._verify_on_diff = verify_on_diff
        self._process: subprocess.Popen[str] | None = None
        self._client: httpx.AsyncClient | None = None
        self._tasks: dict[str, TaskHandle] = {}
        self._worktrees: dict[str, WorktreeInfo] = {}
        self._permission_tasks: set[asyncio.Task[None]] = set()
        self._session_to_task: dict[str, str] = {}
        self._queues: dict[str, asyncio.Queue[CodingEvent | None]] = {}
        self._changed_files: dict[str, set[str]] = {}
        self._sse_task: asyncio.Task[None] | None = None
        self._sse_ready = asyncio.Event()

    async def __aenter__(self) -> OpenCodeBackend:
        await self.start()
        return self

    async def __aexit__(self, *_: object) -> None:
        await self.close()

    async def start(self, cwd: Path | None = None) -> None:
        """Start `opencode serve` on 127.0.0.1 (if no client/base_url injected) and open SSE."""
        if self._client is not None:
            return

        if self._injected_client is not None:
            self._client = self._injected_client
        else:
            if self._base_url is None:
                self._base_url = await asyncio.to_thread(self._spawn_server, cwd)
            self._client = httpx.AsyncClient(
                base_url=self._base_url,
                auth=(self._username, self._password),
                timeout=httpx.Timeout(30.0, read=None),
            )

        self._sse_ready.clear()
        self._sse_task = asyncio.create_task(self._sse_loop())
        await asyncio.wait_for(self._sse_ready.wait(), timeout=self._startup_timeout)

    def _spawn_server(self, cwd: Path | None) -> str:
        env = os.environ.copy()
        env["OPENCODE_SERVER_PASSWORD"] = self._password
        env["OPENCODE_SERVER_USERNAME"] = self._username

        if self._process_factory is not None:
            proc = self._process_factory(cwd=cwd, env=env)
        else:
            exe = shutil.which("opencode")
            if exe is None:
                raise FileNotFoundError("opencode executable not found on PATH")
            proc = subprocess.Popen(
                [exe, "serve", "--hostname", "127.0.0.1", "--port", "0"],
                cwd=cwd,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                env=env,
            )

        self._process = proc
        if proc.stdout is None:
            raise RuntimeError("opencode serve stdout pipe unavailable")

        deadline = time.monotonic() + self._startup_timeout
        while time.monotonic() < deadline:
            line = proc.stdout.readline()
            if not line:
                if proc.poll() is not None:
                    raise RuntimeError(f"opencode serve exited early with code {proc.returncode}")
                continue
            match = _LISTEN_URL_RE.search(line)
            if match:
                # Drain stdout in background so the OS pipe buffer never blocks the server.
                def _drain(pipe: Any = proc.stdout) -> None:
                    with contextlib.suppress(OSError, ValueError):
                        for _ in pipe:
                            pass

                threading.Thread(target=_drain, daemon=True).start()
                return match.group(0)
        raise TimeoutError(
            f"opencode serve did not report listening URL within {self._startup_timeout}s"
        )

    async def _sse_loop(self) -> None:
        assert self._client is not None
        try:
            async with self._client.stream("GET", "/global/event") as resp:
                resp.raise_for_status()
                self._sse_ready.set()
                async for line in resp.aiter_lines():
                    if not line.startswith("data:"):
                        continue
                    raw_json = line[5:].strip()
                    if not raw_json:
                        continue
                    try:
                        payload = json.loads(raw_json)
                    except json.JSONDecodeError:
                        continue
                    if not isinstance(payload, dict):
                        continue
                    if "type" not in payload and isinstance(payload.get("payload"), dict):
                        payload = payload["payload"]
                    self._dispatch_sse(payload)
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            self._sse_ready.set()
            for task_id, queue in self._queues.items():
                await queue.put(CodingEvent(type="error", task_id=task_id, error=str(exc)))
                await queue.put(None)

    def _dispatch_sse(self, payload: dict[str, Any]) -> None:
        props = payload.get("properties")
        if not isinstance(props, dict):
            return
        session_id = props.get("sessionID")
        if not isinstance(session_id, str) or session_id not in self._session_to_task:
            return
        task_id = self._session_to_task[session_id]
        queue = self._queues[task_id]
        handle = self._tasks[task_id]

        for event in _translate_sse_event(task_id, payload):
            if event.type == "file_changed" and event.file_path:
                self._changed_files[task_id].add(event.file_path)
            elif event.type == "permission_request":
                handle.status = "waiting_permission"
                if event.permission_id:
                    ptask = asyncio.create_task(self._handle_permission_request(event))
                    self._permission_tasks.add(ptask)
                    ptask.add_done_callback(self._permission_tasks.discard)
            elif event.type == "done":
                handle.status = "done"
            elif event.type == "error":
                handle.status = "error"
            queue.put_nowait(event)
            if event.type in ("done", "error"):
                queue.put_nowait(None)

    def _require_task(self, task_id: str) -> TaskHandle:
        if task_id not in self._tasks:
            raise KeyError(f"Unknown task_id: {task_id}")
        return self._tasks[task_id]

    async def start_task(
        self,
        repo: Path,
        prompt: str,
        *,
        model: str | None = None,
        agent: str = "build",
    ) -> TaskHandle:
        """Create an OpenCode session for `repo` (or an isolated worktree) and send prompt."""
        if self._client is None:
            await self.start(cwd=repo)
        assert self._client is not None

        worktree_info: WorktreeInfo | None = None
        target_dir = repo
        if self._use_worktrees:
            wt_id = secrets.token_hex(4)
            worktree_info = await asyncio.to_thread(
                create_worktree,
                repo,
                wt_id,
                allowed_roots=self._allowed_roots,
            )
            target_dir = worktree_info.worktree

        resp = await self._client.post(
            "/session",
            params={"directory": str(target_dir)},
            json={},
        )
        resp.raise_for_status()
        session_id = resp.json()["id"]
        task_id = session_id

        handle = TaskHandle(
            task_id=task_id,
            repo=repo,
            worktree=worktree_info.worktree if worktree_info else None,
            branch=worktree_info.branch if worktree_info else None,
            session_id=session_id,
        )
        self._tasks[task_id] = handle
        if worktree_info is not None:
            self._worktrees[task_id] = worktree_info
        self._session_to_task[session_id] = task_id
        self._queues[task_id] = asyncio.Queue()
        self._changed_files[task_id] = set()

        await self._send_prompt(session_id, prompt, model=model, agent=agent)
        return handle

    async def _send_prompt(
        self,
        session_id: str,
        message: str,
        *,
        model: str | None = None,
        agent: str | None = None,
    ) -> None:
        assert self._client is not None
        body: dict[str, Any] = {"parts": [{"type": "text", "text": message}]}
        if agent:
            body["agent"] = agent
        if model and "/" in model:
            provider_id, model_id = model.split("/", 1)
            body["model"] = {"providerID": provider_id, "modelID": model_id}

        resp = await self._client.post(f"/session/{session_id}/prompt_async", json=body)
        resp.raise_for_status()

    async def events(self, task_id: str) -> AsyncIterator[CodingEvent]:
        """Yield normalized `CodingEvent` items for `task_id` until `done` or `error`."""
        self._require_task(task_id)
        queue = self._queues[task_id]
        while True:
            item = await queue.get()
            if item is None:
                break
            yield item

    async def _handle_permission_request(self, event: CodingEvent) -> None:
        """Resolve an OpenCode `permission.asked` event via `permission_handler` (default-deny)."""
        assert event.permission_id is not None
        decision: PermissionDecision = "reject"
        reason: str | None = None

        if self._permission_handler is None:
            reason = "No permission handler configured; default-deny."
        else:
            try:
                result = self._permission_handler(event)
                if inspect.isawaitable(result):
                    resolved = await asyncio.wait_for(result, timeout=self._permission_timeout)
                else:
                    resolved = result
                decision = self._normalize_decision(resolved)
            except TimeoutError:
                decision = "reject"
                reason = "Permission approval timed out; default-deny."
            except Exception as exc:
                decision = "reject"
                reason = f"Permission handler error: {exc}"

        with contextlib.suppress(Exception):
            await self.reply_permission(
                event.task_id, event.permission_id, decision, message=reason
            )

    @staticmethod
    def _normalize_decision(decision: bool | PermissionDecision) -> PermissionDecision:
        if isinstance(decision, bool):
            return "once" if decision else "reject"
        if decision in ("once", "always", "reject"):
            return decision
        raise ValueError(f"Invalid permission decision: {decision!r}")

    async def reply_permission(
        self,
        task_id: str,
        permission_id: str,
        decision: bool | PermissionDecision,
        *,
        message: str | None = None,
    ) -> None:
        """Send a permission reply (`once`, `always`, `reject`) to OpenCode."""
        handle = self._require_task(task_id)
        assert self._client is not None and handle.session_id is not None
        reply = self._normalize_decision(decision)
        body: dict[str, Any] = {"reply": reply}
        if message:
            body["message"] = message

        resp = await self._client.post(f"/permission/{permission_id}/reply", json=body)
        if resp.status_code == 404:
            resp = await self._client.post(
                f"/session/{handle.session_id}/permissions/{permission_id}",
                json={"response": reply},
            )
        resp.raise_for_status()
        handle.status = "running"

    async def send(self, task_id: str, message: str) -> None:
        """Send a follow-up prompt to an existing session."""
        handle = self._require_task(task_id)
        assert handle.session_id is not None
        handle.status = "running"
        await self._send_prompt(handle.session_id, message)

    async def diff(self, task_id: str) -> Diff:
        """Return git worktree diff (with Pixel-run verification) or OpenCode session diff."""
        handle = self._require_task(task_id)
        if task_id in self._worktrees:
            wt = self._worktrees[task_id]
            wt_diff = await asyncio.to_thread(diff_worktree, wt)
            if self._verify_on_diff:
                wt_diff = await asyncio.to_thread(
                    attach_verification_to_diff,
                    wt_diff,
                    wt.worktree,
                    config=self._config,
                )
            return wt_diff

        assert self._client is not None and handle.session_id is not None
        resp = await self._client.get(f"/session/{handle.session_id}/diff")
        resp.raise_for_status()
        items = resp.json()

        files = set(self._changed_files.get(task_id, set()))
        patches: list[str] = []
        insertions = 0
        deletions = 0
        if isinstance(items, list):
            for entry in items:
                if not isinstance(entry, dict):
                    continue
                fpath = entry.get("file") or entry.get("path")
                if fpath:
                    files.add(str(fpath))
                add = entry.get("additions")
                rem = entry.get("deletions")
                if isinstance(add, int):
                    insertions += add
                if isinstance(rem, int):
                    deletions += rem
                diff_text = entry.get("diff") or entry.get("patch")
                if isinstance(diff_text, str) and diff_text:
                    patches.append(diff_text)

        return Diff(
            task_id=task_id,
            patch="\n".join(patches),
            files_changed=sorted(files),
            insertions=insertions,
            deletions=deletions,
        )

    async def apply(self, task_id: str) -> None:
        """Merge worktree changes into the project."""
        self._require_task(task_id)
        if task_id not in self._worktrees:
            raise NotImplementedError("Worktree apply requires use_worktrees=True")
        await asyncio.to_thread(apply_worktree, self._worktrees.pop(task_id))

    async def revert(self, task_id: str) -> None:
        """Discard worktree changes and delete the worktree."""
        self._require_task(task_id)
        if task_id not in self._worktrees:
            raise NotImplementedError("Worktree revert requires use_worktrees=True")
        await asyncio.to_thread(revert_worktree, self._worktrees.pop(task_id))

    async def cancel(self, task_id: str) -> None:
        """Abort an active OpenCode session."""
        handle = self._require_task(task_id)
        assert self._client is not None and handle.session_id is not None
        resp = await self._client.post(f"/session/{handle.session_id}/abort")
        resp.raise_for_status()
        handle.status = "cancelled"
        await self._queues[task_id].put(None)

    async def close(self) -> None:
        """Stop background tasks, close the HTTP client, and terminate `opencode serve`."""
        for ptask in list(self._permission_tasks):
            ptask.cancel()
        if self._permission_tasks:
            await asyncio.gather(*self._permission_tasks, return_exceptions=True)
            self._permission_tasks.clear()

        if self._sse_task is not None:
            self._sse_task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._sse_task
            self._sse_task = None

        if self._client is not None and self._injected_client is None:
            await self._client.aclose()
        self._client = None

        if self._process is not None:
            if self._process.poll() is None:
                if os.name == "nt" and self._process_factory is None:
                    await asyncio.to_thread(
                        subprocess.run,
                        ["taskkill", "/F", "/T", "/PID", str(self._process.pid)],
                        capture_output=True,
                        check=False,
                    )
                else:
                    self._process.terminate()
                    try:
                        await asyncio.to_thread(self._process.wait, 5)
                    except subprocess.TimeoutExpired:
                        self._process.kill()
            self._process = None
