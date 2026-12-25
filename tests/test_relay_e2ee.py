"""Tests for optional E2E encryption of relay payloads (P6-23)."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pytest
from cryptography.exceptions import InvalidTag

from pixel.gateway import (
    RelayJobHandler,
    decrypt_bytes,
    decrypt_text,
    encrypt_bytes,
    encrypt_text,
    generate_e2e_key,
)


def test_e2ee_text_and_bytes_roundtrip_and_wrong_key_rejected() -> None:
    k1 = generate_e2e_key()
    k2 = generate_e2e_key()

    ct_text = encrypt_text("secret message", k1)
    assert ct_text.startswith("e2ee:v1:")
    assert "secret" not in ct_text
    assert decrypt_text(ct_text, k1) == "secret message"
    with pytest.raises(InvalidTag):
        decrypt_text(ct_text, k2)

    ct_bytes = encrypt_bytes(b"\x01\x02\x03\x04", k1)
    assert ct_bytes.startswith(b"E2EEv1:")
    assert decrypt_bytes(ct_bytes, k1) == b"\x01\x02\x03\x04"
    with pytest.raises(InvalidTag):
        decrypt_bytes(ct_bytes, k2)


def test_relay_job_handler_e2ee_decrypts_input_and_encrypts_output() -> None:
    key = generate_e2e_key()
    seen_prompts: list[str] = []
    sent_results: list[str] = []

    class _FakeClient:
        async def send_job_status(self, job_id: str, status: str, *, result=None, error=None):
            del job_id, error
            if status == "done" and result is not None:
                sent_results.append(result)

        async def send_job_event(self, *args, **kwargs):
            del args, kwargs

        async def download_and_ack_blob(self, blob_id: str) -> bytes:
            del blob_id
            return b""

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
                            text="Private answer",
                        )
                    ]
                )
            )

    handler = RelayJobHandler(
        relay_client=_FakeClient(),  # type: ignore[arg-type]
        runner=_FakeRunner(),
        e2e_key=key,
    )
    asyncio.run(
        handler.handle_job(
            {
                "job_id": "job-e2e-1",
                "device_id": "phone-1",
                "text": encrypt_text("Hello privately", key),
            }
        )
    )
    handler.close()

    assert seen_prompts == ["Hello privately"]
    assert sent_results[0].startswith("e2ee:v1:")
    assert "Private" not in sent_results[0]
    assert decrypt_text(sent_results[0], key) == "Private answer"
