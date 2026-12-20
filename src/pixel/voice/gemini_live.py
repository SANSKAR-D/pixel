"""Optional Gemini Live (ADK bidi) comparison behind feature flag (P5-10)."""

from __future__ import annotations

import argparse
import asyncio
import time
from collections.abc import Callable, Sequence
from typing import Any

import numpy as np
from google.adk.agents import LlmAgent
from google.adk.agents.live_request_queue import LiveRequestQueue
from google.adk.agents.run_config import RunConfig, StreamingMode
from google.adk.runners import Runner
from google.adk.sessions import InMemorySessionService
from google.genai import types
from pydantic import BaseModel

from pixel.config import PixelConfig, load_config


class GeminiLiveResult(BaseModel):
    """Output and latency metrics from one Gemini Live bidi turn."""

    text: str = ""
    audio_bytes: int = 0
    first_byte_latency_ms: float = 0.0
    total_latency_ms: float = 0.0


def float32_to_pcm16_bytes(samples: Sequence[float]) -> bytes:
    """Convert mono float32 samples in [-1, 1] to little-endian 16-bit PCM bytes."""
    arr = np.asarray(samples, dtype=np.float32)
    if arr.size == 0:
        return b""
    pcm = np.clip(arr * 32767.0, -32768.0, 32767.0).astype("<i2")
    return pcm.tobytes()


class GeminiLiveClient:
    """ADK bidirectional (`run_live`) client gated by `voice.gemini_live_enabled`."""

    def __init__(
        self,
        *,
        enabled: bool = False,
        model: str = "gemini-2.5-flash-native-audio-preview-12-2025",
        runner: Any = None,
        response_modalities: Sequence[str] = ("AUDIO", "TEXT"),
    ) -> None:
        self.enabled = enabled
        self.model = model
        self._runner = runner
        self.response_modalities = list(response_modalities)

    def _get_runner(self) -> Any:
        if self._runner is None:
            agent = LlmAgent(
                name="pixel_live_agent",
                model=self.model,
                instruction="You are Pixel, a concise voice assistant. Reply briefly.",
            )
            self._runner = Runner(
                app_name="pixel",
                agent=agent,
                session_service=InMemorySessionService(),
                auto_create_session=True,
            )
        return self._runner

    async def send_audio_turn(
        self,
        samples: Sequence[float],
        *,
        sample_rate: int = 16_000,
        session_id: str = "live-session",
    ) -> GeminiLiveResult:
        """Stream one audio utterance to ADK `run_live` and measure latency."""
        if not self.enabled:
            raise RuntimeError(
                "Gemini Live is disabled (set voice.gemini_live_enabled=true to enable)"
            )

        pcm = float32_to_pcm16_bytes(samples)
        queue = LiveRequestQueue()
        t0 = time.perf_counter()
        queue.send_realtime(types.Blob(data=pcm, mime_type=f"audio/pcm;rate={sample_rate}"))
        queue.send_audio_stream_end()

        run_cfg = RunConfig(
            streaming_mode=StreamingMode.BIDI,
            response_modalities=self.response_modalities,
        )
        runner = self._get_runner()
        texts: list[str] = []
        audio_bytes = 0
        first_ms: float | None = None

        try:
            async for event in runner.run_live(
                user_id="voice-user",
                session_id=session_id,
                live_request_queue=queue,
                run_config=run_cfg,
            ):
                content = getattr(event, "content", None)
                parts = getattr(content, "parts", None) if content is not None else None
                if parts:
                    for part in parts:
                        part_text = getattr(part, "text", None)
                        inline = getattr(part, "inline_data", None)
                        if part_text or (inline and getattr(inline, "data", None)):
                            if first_ms is None:
                                first_ms = (time.perf_counter() - t0) * 1000.0
                        if part_text:
                            texts.append(part_text)
                        if inline and getattr(inline, "data", None):
                            audio_bytes += len(inline.data)
                if getattr(event, "turn_complete", False):
                    break
        finally:
            queue.close()

        total_ms = (time.perf_counter() - t0) * 1000.0
        return GeminiLiveResult(
            text="".join(texts).strip(),
            audio_bytes=audio_bytes,
            first_byte_latency_ms=round(first_ms if first_ms is not None else total_ms, 2),
            total_latency_ms=round(total_ms, 2),
        )


def create_gemini_live_client(config: PixelConfig | None = None) -> GeminiLiveClient:
    """Build a `GeminiLiveClient` from `PixelConfig`."""
    cfg = config if config is not None else load_config()
    return GeminiLiveClient(
        enabled=cfg.voice.gemini_live_enabled,
        model=cfg.voice.gemini_live_model,
    )


async def compare_local_vs_live(
    samples: Sequence[float],
    *,
    local_pipeline: Callable[[Sequence[float]], str],
    live_client: GeminiLiveClient,
    sample_rate: int = 16_000,
) -> dict[str, Any]:
    """Compare local cascaded voice latency against Gemini Live bidi latency."""
    t_local = time.perf_counter()
    local_text = local_pipeline(samples)
    local_ms = round((time.perf_counter() - t_local) * 1000.0, 2)

    live_res = await live_client.send_audio_turn(samples, sample_rate=sample_rate)
    return {
        "local": {"text": local_text, "total_latency_ms": local_ms, "offline": True},
        "gemini_live": {
            "text": live_res.text,
            "audio_bytes": live_res.audio_bytes,
            "first_byte_latency_ms": live_res.first_byte_latency_ms,
            "total_latency_ms": live_res.total_latency_ms,
            "offline": False,
        },
    }


def main() -> None:
    from dotenv import load_dotenv

    load_dotenv()
    parser = argparse.ArgumentParser(description="Test Gemini Live (ADK bidi) comparison")
    parser.add_argument("--enable", action="store_true", help="Override feature flag to enabled")
    parser.add_argument("--model", type=str, default=None)
    args = parser.parse_args()

    cfg = load_config()
    client = GeminiLiveClient(
        enabled=args.enable or cfg.voice.gemini_live_enabled,
        model=args.model or cfg.voice.gemini_live_model,
        response_modalities=("AUDIO",),
    )
    if not client.enabled:
        print("Gemini Live is disabled (voice.gemini_live_enabled=false). Pass --enable to test.")
        return

    from .tts import KokoroTTS

    tts = KokoroTTS()
    audio, sr = tts.synthesize("Hello Pixel, what is two plus two?")
    if sr != 16_000 and audio:
        n_out = max(1, int(round(len(audio) * 16_000 / sr)))
        audio = np.interp(
            np.linspace(0.0, 1.0, n_out, endpoint=False),
            np.linspace(0.0, 1.0, len(audio), endpoint=False),
            np.asarray(audio, dtype=np.float32),
        ).tolist()
    res = asyncio.run(client.send_audio_turn(audio, sample_rate=16_000))
    print(f"Gemini Live: first_byte={res.first_byte_latency_ms}ms total={res.total_latency_ms}ms")
    print(f"Reply: {res.text!r} (audio_bytes={res.audio_bytes})")


if __name__ == "__main__":
    main()
