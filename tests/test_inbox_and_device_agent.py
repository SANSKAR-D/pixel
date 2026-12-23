"""Tests for inbox tools, device_agent, and photo_received flow (P6-21)."""

from __future__ import annotations

import asyncio
from pathlib import Path
from types import SimpleNamespace

import pytest

from pixel.agents.device import create_device_agent
from pixel.gateway import RelayJobHandler
from pixel.tools.inbox import create_inbox_tools, save_inbox_attachment


def test_save_inbox_attachment_blocks_traversal(tmp_path: Path) -> None:
    saved = save_inbox_attachment("photo.jpg", b"jpeg-data", inbox_dir=tmp_path)
    assert saved.exists()
    assert saved.read_bytes() == b"jpeg-data"

    with pytest.raises(ValueError, match="Invalid attachment"):
        save_inbox_attachment("..", b"bad", inbox_dir=tmp_path)


def test_inbox_list_and_describe_and_device_agent(tmp_path: Path) -> None:
    save_inbox_attachment("note.txt", b"hello", inbox_dir=tmp_path)
    tools = {fn.__name__: fn for fn in create_inbox_tools(inbox_dir=tmp_path)}

    listed = tools["inbox_list"]()
    assert listed["count"] == 1
    assert listed["files"][0]["name"] == "note.txt"

    desc = tools["inbox_describe"]("note.txt")
    assert desc["name"] == "note.txt"
    assert "Non-image attachment" in desc["description"]

    missing = tools["inbox_describe"]("nope.jpg")
    assert "error" in missing

    agent = create_device_agent(inbox_dir=tmp_path)
    assert agent.name == "device_agent"


def test_relay_job_handler_downloads_photo_ref_and_passes_to_runner(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr("pixel.tools.inbox.DEFAULT_INBOX_DIR", tmp_path)
    seen_prompts: list[str] = []

    class _FakeClient:
        async def send_job_status(self, *args, **kwargs):
            del args, kwargs

        async def send_job_event(self, *args, **kwargs):
            del args, kwargs

        async def download_and_ack_blob(self, blob_id: str) -> bytes:
            assert blob_id == "blob-photo-1"
            return b"\xff\xd8\xff\xe0"

    class _FakeRunner:
        async def run_async(self, *, user_id: str, session_id: str, new_message):
            del user_id, session_id
            seen_prompts.append(new_message.parts[0].text)
            yield SimpleNamespace(
                content=SimpleNamespace(
                    parts=[
                        SimpleNamespace(
                            function_call=None,
                            function_response=None,
                            text="Photo inspected.",
                        )
                    ]
                )
            )

    handler = RelayJobHandler(relay_client=_FakeClient(), runner=_FakeRunner())  # type: ignore[arg-type]
    asyncio.run(
        handler.handle_job(
            {
                "job_id": "job-photo-1",
                "device_id": "phone-1",
                "text": "what is this",
                "photo_ref": "blob-photo-1",
            }
        )
    )
    handler.close()

    assert (tmp_path / "blob-photo-1.jpg").exists()
    assert "photo_received: saved as blob-photo-1.jpg in inbox" in seen_prompts[0]
