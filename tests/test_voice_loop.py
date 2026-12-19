"""Tests for VoiceLoop wiring: wake -> VAD -> STT -> orchestrator -> TTS (P4-07)."""

from __future__ import annotations

import time
import unittest
from collections.abc import AsyncGenerator, Sequence

from google.adk.models.base_llm import BaseLlm
from google.adk.models.llm_request import LlmRequest
from google.adk.models.llm_response import LlmResponse
from google.genai import types

from pixel.agents.orchestrator import create_orchestrator
from pixel.config import AgentConfig, PixelConfig
from pixel.voice import (
    Endpointer,
    EnergyVad,
    PlaybackController,
    VoiceLoop,
    WakeWordListener,
    create_orchestrator_responder,
)


class _FakeWakeDetector:
    def __init__(self, scores: list[float]) -> None:
        self._scores = list(scores)

    def score(self, samples: Sequence[float]) -> float:
        del samples
        return self._scores.pop(0) if self._scores else 0.0

    def reset(self) -> None:
        return None


class _FakeStt:
    def stream(self, samples: Sequence[float], *, sample_rate: int = 16_000):
        del samples, sample_rate
        return iter(())

    def transcribe(self, samples: Sequence[float], *, sample_rate: int = 16_000) -> str:
        del samples, sample_rate
        return "What is 2 plus 2?"


class _FakeTts:
    def __init__(self) -> None:
        self.spoken_texts: list[str] = []

    def synthesize(self, text: str) -> tuple[list[float], int]:
        self.spoken_texts.append(text)
        return [0.1, 0.2], 1000

    def stream(self, text: str):
        del text
        return iter(())


class _FakeOutput:
    def __init__(self) -> None:
        self.played: list[list[float]] = []

    def play(self, samples: Sequence[float], sample_rate: int = 24_000) -> None:
        del sample_rate
        self.played.append(list(samples))

    def stop(self) -> None:
        return None


class _StubVoiceLlm(BaseLlm):
    model: str = "stub-voice-llm"

    async def generate_content_async(
        self, llm_request: LlmRequest, stream: bool = False
    ) -> AsyncGenerator[LlmResponse]:
        del llm_request, stream
        yield LlmResponse(
            content=types.Content(
                role="model",
                parts=[
                    types.Part(
                        text="2 plus 2 equals 4. Extra details and explanation appear on screen."
                    )
                ],
            )
        )


class VoiceLoopTests(unittest.TestCase):
    def test_wake_vad_stt_orchestrator_tts_end_to_end(self) -> None:
        cfg = PixelConfig(agent=AgentConfig(name="orchestrator", model="stub-voice-llm"))
        agent = create_orchestrator(config=cfg)
        agent.model = _StubVoiceLlm()
        responder = create_orchestrator_responder(agent=agent, config=cfg)

        wake = WakeWordListener(_FakeWakeDetector([0.1, 0.9]), threshold=0.5, cooldown_ms=500)
        endpointer = Endpointer(
            EnergyVad(threshold_rms=0.05),
            sample_rate=1000,
            min_speech_ms=50,
            silence_ms=100,
        )
        tts = _FakeTts()
        out = _FakeOutput()
        captions: list[tuple[str, str]] = []

        with PlaybackController(out) as player:
            loop = VoiceLoop(
                wake_listener=wake,
                endpointer=endpointer,
                stt=_FakeStt(),
                responder=responder,
                tts=tts,
                playback=player,
                tts_mode="brief",
                on_caption=lambda t, r: captions.append((t, r)),
            )

            silence = [0.0] * 50
            speech = [0.2] * 50

            # Frame 1: below wake threshold -> stays IDLE_WAKE.
            loop.process_frame(silence, now=1.0)
            self.assertEqual(loop.state, "IDLE_WAKE")

            # Frame 2: wake triggers -> transitions to LISTENING.
            loop.process_frame(speech, now=2.0)
            self.assertEqual(loop.state, "LISTENING")

            # Speech + 100ms silence -> STT -> orchestrator -> brief TTS + full caption.
            loop.process_frame(speech, now=2.05)
            loop.process_frame(silence, now=2.10)
            reply = loop.process_frame(silence, now=2.15)
            self.assertEqual(
                reply,
                "2 plus 2 equals 4. Extra details and explanation appear on screen.",
            )
            self.assertEqual(loop.state, "IDLE_WAKE")
            self.assertEqual(len(captions), 1)
            self.assertEqual(captions[0][0], "What is 2 plus 2?")
            self.assertEqual(tts.spoken_texts, ["2 plus 2 equals 4.", "The rest is on screen."])

            deadline = time.monotonic() + 1.0
            while len(out.played) < 2 and time.monotonic() < deadline:
                time.sleep(0.02)
            self.assertEqual(len(out.played), 2)

    def test_listen_timeout_returns_to_idle_wake(self) -> None:
        wake = WakeWordListener(_FakeWakeDetector([0.9]), threshold=0.5)
        endpointer = Endpointer(EnergyVad(threshold_rms=0.05), sample_rate=1000)
        loop = VoiceLoop(
            wake_listener=wake,
            endpointer=endpointer,
            stt=_FakeStt(),
            responder=lambda t: t,
            listen_timeout_s=1.0,
        )
        loop.process_frame([0.0] * 50, now=1.0)
        self.assertEqual(loop.state, "LISTENING")
        loop.process_frame([0.0] * 50, now=2.5)
        self.assertEqual(loop.state, "IDLE_WAKE")


if __name__ == "__main__":
    unittest.main()
