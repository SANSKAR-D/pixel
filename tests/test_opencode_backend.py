"""Offline unit tests for OpenCodeBackend (P1-11)."""

from __future__ import annotations

import asyncio
import io
import json
import unittest
from pathlib import Path
from typing import Any

import httpx

from pixel.coding import CodingBackend, OpenCodeBackend


class _FakeProcess:
    def __init__(self, url_line: str) -> None:
        self.stdout = io.StringIO(url_line + "\n")
        self.returncode: int | None = None
        self.terminated = False

    def poll(self) -> int | None:
        return self.returncode

    def terminate(self) -> None:
        self.terminated = True
        self.returncode = 0

    def wait(self, timeout: float | None = None) -> int:
        del timeout
        return 0

    def kill(self) -> None:
        self.returncode = -9


class _AsyncSseStream(httpx.AsyncByteStream):
    def __init__(self, lines: list[bytes]) -> None:
        self._lines = lines

    async def __aiter__(self):
        for line in self._lines:
            yield line
            await asyncio.sleep(0)


class OpenCodeBackendTests(unittest.TestCase):
    def test_protocol_and_full_mock_lifecycle(self) -> None:
        seen_requests: list[tuple[str, str, dict[str, Any] | None]] = []
        prompt_sent = asyncio.Event()

        class _MockAsyncStream(httpx.AsyncByteStream):
            async def __aiter__(self):
                yield b'data: {"type":"server.connected","properties":{}}\n\n'
                await prompt_sent.wait()
                events = [
                    {
                        "type": "message.part.updated",
                        "properties": {
                            "sessionID": "ses_123",
                            "part": {
                                "type": "tool",
                                "tool": "write",
                                "state": {"input": {"filePath": "a.py"}},
                            },
                        },
                    },
                    {
                        "type": "message.part.updated",
                        "properties": {
                            "sessionID": "ses_123",
                            "part": {"type": "patch", "files": ["a.py"]},
                        },
                    },
                    {
                        "type": "session.diff",
                        "properties": {"sessionID": "ses_123", "diff": [{"file": "a.py"}]},
                    },
                    {
                        "type": "message.part.updated",
                        "properties": {
                            "sessionID": "ses_123",
                            "part": {"type": "text", "text": "Created a.py"},
                        },
                    },
                    {"type": "session.idle", "properties": {"sessionID": "ses_123"}},
                ]
                for ev in events:
                    yield f"data: {json.dumps(ev)}\n\n".encode()
                    await asyncio.sleep(0)

        def _handler(request: httpx.Request) -> httpx.Response:
            if request.url.path == "/global/event":
                return httpx.Response(200, stream=_MockAsyncStream())
            body = json.loads(request.content.decode("utf-8")) if request.content else None
            seen_requests.append((request.method, request.url.path, body))
            if request.method == "POST" and request.url.path == "/session":
                return httpx.Response(200, json={"id": "ses_123"})
            if request.method == "POST" and request.url.path == "/session/ses_123/prompt_async":
                prompt_sent.set()
                return httpx.Response(204)
            if request.method == "GET" and request.url.path == "/session/ses_123/diff":
                return httpx.Response(
                    200,
                    json=[{"file": "a.py", "additions": 2, "deletions": 0, "diff": "+print(1)"}],
                )
            if request.method == "POST" and request.url.path == "/session/ses_123/abort":
                return httpx.Response(200, json=True)
            return httpx.Response(404)

        client = httpx.AsyncClient(
            base_url="http://127.0.0.1:4096",
            auth=("opencode", "secret"),
            transport=httpx.MockTransport(_handler),
        )

        async def _run() -> None:
            backend = OpenCodeBackend(password="secret", client=client)
            self.assertIsInstance(backend, CodingBackend)
            async with backend:
                handle = await backend.start_task(
                    Path("."), "Create a.py", model="google/gemini-flash-latest"
                )
                self.assertEqual(handle.session_id, "ses_123")
                events = [ev async for ev in backend.events(handle.task_id)]
                self.assertEqual(
                    [e.type for e in events],
                    ["tool_use", "file_changed", "file_changed", "text", "done"],
                )
                self.assertEqual(handle.status, "done")

                diff = await backend.diff(handle.task_id)
                self.assertEqual(diff.files_changed, ["a.py"])
                self.assertEqual(diff.insertions, 2)
                self.assertIn("+print(1)", diff.patch)

                await backend.send(handle.task_id, "Follow up")
                await backend.cancel(handle.task_id)
                self.assertEqual(handle.status, "cancelled")

                with self.assertRaises(NotImplementedError):
                    await backend.apply(handle.task_id)
                with self.assertRaises(NotImplementedError):
                    await backend.revert(handle.task_id)

        asyncio.run(_run())
        asyncio.run(client.aclose())
        methods = [(m, p) for m, p, _ in seen_requests]
        self.assertIn(("POST", "/session"), methods)
        self.assertIn(("POST", "/session/ses_123/prompt_async"), methods)
        self.assertIn(("POST", "/session/ses_123/abort"), methods)

    def test_spawn_server_parses_loopback_url_and_cleans_up(self) -> None:
        fake_proc = _FakeProcess("opencode server listening on http://127.0.0.1:54321")
        captured_env: dict[str, str] = {}

        def _factory(*, cwd: Path | None, env: dict[str, str]) -> _FakeProcess:
            del cwd
            captured_env.update(env)
            return fake_proc

        backend = OpenCodeBackend(password="pw-123", process_factory=_factory)  # type: ignore[arg-type]
        url = backend._spawn_server(Path("."))
        self.assertEqual(url, "http://127.0.0.1:54321")
        self.assertEqual(captured_env["OPENCODE_SERVER_PASSWORD"], "pw-123")
        asyncio.run(backend.close())
        self.assertTrue(fake_proc.terminated)

    def _run_permission_case(self, mode: str) -> tuple[list[str], list[dict[str, Any]]]:
        replies: list[dict[str, Any]] = []
        prompt_sent = asyncio.Event()
        reply_received = asyncio.Event()

        class _PermSseStream(httpx.AsyncByteStream):
            async def __aiter__(self):
                yield b'data: {"type":"server.connected","properties":{}}\n\n'
                await prompt_sent.wait()
                yield (
                    b'data: {"type":"permission.asked","properties":'
                    b'{"id":"per_1","sessionID":"ses_p","permission":"bash"}}\n\n'
                )
                await reply_received.wait()
                yield (b'data: {"type":"session.idle","properties":{"sessionID":"ses_p"}}\n\n')

        def _handler(request: httpx.Request) -> httpx.Response:
            if request.url.path == "/global/event":
                return httpx.Response(200, stream=_PermSseStream())
            if request.method == "POST" and request.url.path == "/session":
                return httpx.Response(200, json={"id": "ses_p"})
            if request.method == "POST" and request.url.path == "/session/ses_p/prompt_async":
                prompt_sent.set()
                return httpx.Response(204)
            if request.method == "POST" and request.url.path == "/permission/per_1/reply":
                replies.append(json.loads(request.content.decode("utf-8")))
                reply_received.set()
                return httpx.Response(200, json=True)
            return httpx.Response(404)

        client = httpx.AsyncClient(
            base_url="http://127.0.0.1:4096",
            auth=("opencode", "secret"),
            transport=httpx.MockTransport(_handler),
        )

        async def _approve(_ev: Any) -> bool:
            return True

        async def _slow(_ev: Any) -> bool:
            await asyncio.sleep(1.0)
            return True

        perm_handler = _approve if mode == "approve" else (_slow if mode == "timeout" else None)

        async def _run() -> list[str]:
            backend = OpenCodeBackend(
                password="secret",
                client=client,
                permission_handler=perm_handler,
                permission_timeout=0.05,
            )
            async with backend:
                handle = await backend.start_task(Path("."), "Run echo")
                evs = [ev async for ev in backend.events(handle.task_id)]
                return [e.type for e in evs]

        ev_types = asyncio.run(_run())
        asyncio.run(client.aclose())
        return ev_types, replies

    def test_permission_asked_handler_and_default_deny_on_timeout(self) -> None:
        for mode, expected_reply in (
            ("approve", "once"),
            ("none", "reject"),
            ("timeout", "reject"),
        ):
            with self.subTest(mode=mode):
                ev_types, replies = self._run_permission_case(mode)
                self.assertEqual(ev_types, ["permission_request", "done"])
                self.assertEqual(len(replies), 1)
                self.assertEqual(replies[0]["reply"], expected_reply)


if __name__ == "__main__":
    unittest.main()
