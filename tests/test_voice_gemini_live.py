"""Tests for optional Gemini Live (ADK bidi) comparison behind feature flag (P5-10)."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pytest

from pixel.config import load_config
from pixel.voice import (
    GeminiLiveClient,
    compare_local_vs_live,
    create_gemini_live_client,
    float32_to_pcm16_bytes,
)


class _FakeRunner:
    def __init__(self) -> None:
        self.calls: list[dict] = []

    async def run_live(self, **kwargs):
        self.calls.append(kwargs)
        q = kwargs["live_request_queue"]
        req = await q.get()
        assert req.blob is not None
        assert req.blob.mime_type == "audio/pcm;rate=16000"
        yield SimpleNamespace(
            content=SimpleNamespace(
                parts=[
                    SimpleNamespace(text="It is 3:30 PM.", inline_data=None),
                    SimpleNamespace(
                        text=None, inline_data=SimpleNamespace(data=b"\x01\x02\x03\x04")
                    ),
                ]
            )
        )


def test_gemini_live_disabled_by_default_and_raises() -> None:
    cfg = load_config()
    assert cfg.voice.gemini_live_enabled is False
    client = create_gemini_live_client(cfg)
    assert client.enabled is False

    with pytest.raises(RuntimeError, match="disabled"):
        asyncio.run(client.send_audio_turn([0.1] * 320))


def test_float32_to_pcm16_bytes() -> None:
    pcm = float32_to_pcm16_bytes([0.0, 1.0, -1.0])
    assert len(pcm) == 6


def test_gemini_live_client_and_comparison_with_mock_runner() -> None:
    runner = _FakeRunner()
    client = GeminiLiveClient(enabled=True, runner=runner)

    res = asyncio.run(client.send_audio_turn([0.1] * 512, sample_rate=16_000))
    assert res.text == "It is 3:30 PM."
    assert res.audio_bytes == 4
    assert res.first_byte_latency_ms >= 0.0
    assert res.total_latency_ms >= res.first_byte_latency_ms
    assert len(runner.calls) == 1

    comp = asyncio.run(
        compare_local_vs_live(
            [0.1] * 512,
            local_pipeline=lambda _s: "Local reply.",
            live_client=client,
        )
    )
    assert comp["local"]["text"] == "Local reply."
    assert comp["local"]["offline"] is True
    assert comp["gemini_live"]["text"] == "It is 3:30 PM."
    assert comp["gemini_live"]["offline"] is False
