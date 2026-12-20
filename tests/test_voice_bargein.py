"""Tests for BargeInController and SPEAKING -> LISTENING state machine (P5-06)."""

from __future__ import annotations

import time

import numpy as np

from pixel.config import load_config
from pixel.voice import (
    BargeInController,
    Endpointer,
    EnergyVad,
    PlaybackController,
    SpeakerVerifier,
    SpectralSpeakerEmbedder,
    TranscriptSegment,
    VoiceLoop,
)


def _synth_voice(f0: float, duration_s: float = 0.5, sr: int = 16_000) -> list[float]:
    t = np.arange(int(duration_s * sr), dtype=np.float32) / sr
    sig = (
        0.5 * np.sin(2.0 * np.pi * f0 * t)
        + 0.3 * np.sin(2.0 * np.pi * 2.0 * f0 * t)
        + 0.15 * np.sin(2.0 * np.pi * 3.0 * f0 * t)
    )
    return (0.4 * sig).astype(np.float32).tolist()


class _FakeOutput:
    def __init__(self) -> None:
        self.played: list[tuple[list[float], int]] = []
        self.stopped = False

    def play(self, samples, sample_rate: int = 16_000) -> None:
        self.played.append((list(samples), sample_rate))

    def stop(self) -> None:
        self.stopped = True


class _FakeTTS:
    def synthesize(self, text: str) -> tuple[list[float], int]:
        del text
        # 2.0 s of audio at 16 kHz so playback stays active during test.
        return [0.05] * 32_000, 16_000

    def stream(self, text: str, *, mode: str = "brief"):
        del text, mode
        return iter(())


class _FakeSTT:
    def transcribe(self, samples, *, sample_rate: int = 16_000) -> str:
        del samples, sample_rate
        return "tell me a story"

    def stream(self, samples, *, sample_rate: int = 16_000):
        del samples, sample_rate
        yield TranscriptSegment(text="tell me a story", start_s=0.0, end_s=0.1)


def _make_verifier() -> SpeakerVerifier:
    embedder = SpectralSpeakerEmbedder()
    owner_emb = embedder.embed(_synth_voice(130.0, duration_s=1.0))
    return SpeakerVerifier(owner_emb, embedder=embedder, threshold=0.72)


def test_barge_in_owner_interrupts_speaking_and_enters_listening() -> None:
    out = _FakeOutput()
    verifier = _make_verifier()
    vad = EnergyVad(threshold_rms=0.02)

    with PlaybackController(out) as playback:
        barge_in = BargeInController(
            vad=vad,
            verifier=verifier,
            playback=playback,
            sample_rate=16_000,
            min_speech_ms=150,
        )
        events = []
        loop = VoiceLoop(
            wake_listener=None,
            endpointer=Endpointer(vad, sample_rate=16_000, min_speech_ms=64, silence_ms=64),
            stt=_FakeSTT(),
            responder=lambda _t: "Here is a long story for you.",
            tts=_FakeTTS(),
            playback=playback,
            barge_in=barge_in,
            on_barge_in=events.append,
            require_wake_word=False,
        )

        # Trigger TTS playback -> enters SPEAKING.
        owner_speech = _synth_voice(130.0, duration_s=0.25)
        silence = [0.0] * 512
        for i in range(0, len(owner_speech), 512):
            loop.process_frame(owner_speech[i : i + 512], now=1.0 + i * 0.001)
        loop.process_frame(silence, now=1.2)
        loop.process_frame(silence, now=1.25)
        assert loop.state == "SPEAKING"

        # Wait briefly so playback worker is actively playing.
        deadline = time.monotonic() + 1.0
        while not playback.is_playing and time.monotonic() < deadline:
            time.sleep(0.01)

        # Short transient (< 150 ms) must not trigger barge-in.
        assert barge_in.process_frame(owner_speech[:512]) is None
        assert barge_in.process_frame(silence) is None
        assert loop.state == "SPEAKING"

        # Sustained owner speech (>= 150 ms) triggers barge-in -> LISTENING.
        for i in range(0, 512 * 5, 512):
            loop.process_frame(owner_speech[i : i + 512], now=2.0 + i * 0.001)

        assert loop.state == "LISTENING"
        assert out.stopped is True
        assert len(events) == 1
        assert events[0].triggered is True
        assert events[0].speaker_score is not None and events[0].speaker_score >= 0.72
        assert loop.endpointer.is_speaking is True


def test_barge_in_rejects_impostor_and_keeps_speaking() -> None:
    out = _FakeOutput()
    verifier = _make_verifier()
    vad = EnergyVad(threshold_rms=0.02)

    with PlaybackController(out) as playback:
        barge_in = BargeInController(
            vad=vad,
            verifier=verifier,
            playback=playback,
            sample_rate=16_000,
            min_speech_ms=150,
        )
        loop = VoiceLoop(
            wake_listener=None,
            endpointer=Endpointer(vad, sample_rate=16_000),
            stt=_FakeSTT(),
            responder=lambda _t: "Still talking.",
            tts=_FakeTTS(),
            playback=playback,
            barge_in=barge_in,
            require_wake_word=False,
        )
        playback.enqueue([0.05] * 32_000, sample_rate=16_000)
        deadline = time.monotonic() + 1.0
        while not playback.is_playing and time.monotonic() < deadline:
            time.sleep(0.01)

        loop.state = "SPEAKING"
        impostor = _synth_voice(420.0, duration_s=0.3)
        for i in range(0, 512 * 6, 512):
            loop.process_frame(impostor[i : i + 512], now=3.0 + i * 0.001)

        assert loop.state == "SPEAKING"
        assert out.stopped is False


def test_barge_in_config_defaults() -> None:
    cfg = load_config()
    assert cfg.voice.barge_in_enabled is True
    assert cfg.voice.barge_in_min_speech_ms == 150
