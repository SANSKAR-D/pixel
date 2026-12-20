"""Tests for Active Noise Cancellation (ANC) in the capture chain (P5-02)."""

from __future__ import annotations

import numpy as np
import pytest

from pixel.config import load_config
from pixel.voice import (
    Endpointer,
    EnergyVad,
    NoiseSuppressedInput,
    SpectralNoiseSuppressor,
    TranscriptSegment,
    VoiceLoop,
    create_noise_suppressor,
)


def _rms(arr: np.ndarray) -> float:
    return float(np.sqrt(np.mean(np.square(arr))))


def test_spectral_noise_suppressor_attenuates_noise_and_preserves_tone() -> None:
    rng = np.random.default_rng(42)
    anc = SpectralNoiseSuppressor()
    frame_len = 512

    # Warm up noise floor with 10 frames of stationary background noise.
    last_noise = np.zeros(frame_len, dtype=np.float32)
    raw_noise_rms = 0.0
    for _ in range(10):
        noise = (rng.normal(0.0, 0.05, frame_len)).astype(np.float32)
        raw_noise_rms = _rms(noise)
        last_noise = np.asarray(anc.suppress(noise), dtype=np.float32)

    assert _rms(last_noise) < 0.35 * raw_noise_rms

    # Add a strong 440 Hz tone on top of the same noise; tone should survive attenuation.
    t = np.arange(frame_len, dtype=np.float32) / 16_000.0
    tone = 0.3 * np.sin(2.0 * np.pi * 440.0 * t).astype(np.float32)
    noisy_tone = tone + rng.normal(0.0, 0.05, frame_len).astype(np.float32)
    cleaned = np.asarray(anc.suppress(noisy_tone), dtype=np.float32)

    assert cleaned.shape == (frame_len,)
    assert _rms(cleaned) > 0.5 * _rms(tone)


def test_spectral_noise_suppressor_edge_cases_and_reset() -> None:
    anc = SpectralNoiseSuppressor()
    assert anc.suppress([]) == []
    assert anc.suppress([0.1, -0.1]) == pytest.approx([0.1, -0.1], abs=1e-6)
    anc.suppress(np.ones(512, dtype=np.float32) * 0.05)
    assert anc._noise_psd is not None
    anc.reset()
    assert anc._noise_psd is None


class _FakeMic:
    def __init__(self, frames: list[list[float] | None]) -> None:
        self._frames = list(frames)
        self.started = False
        self.stopped = False

    def start(self) -> None:
        self.started = True

    def read(self, timeout: float | None = None) -> list[float] | None:
        del timeout
        return self._frames.pop(0) if self._frames else None

    def stop(self) -> None:
        self.stopped = True


def test_noise_suppressed_input_wraps_audio_input() -> None:
    rng = np.random.default_rng(7)
    noise = rng.normal(0.0, 0.05, 512).astype(np.float32).tolist()
    mic = _FakeMic([noise, None])
    anc = SpectralNoiseSuppressor()
    wrapped = NoiseSuppressedInput(mic, anc)

    with wrapped:
        assert mic.started is True
        out = wrapped.read(timeout=0.05)
        assert out is not None and len(out) == 512
        assert _rms(np.asarray(out)) < _rms(np.asarray(noise))
        assert wrapped.read(timeout=0.05) is None
    assert mic.stopped is True


class _RecordingAnc:
    def __init__(self) -> None:
        self.calls = 0

    def reset(self) -> None:
        self.calls = 0

    def suppress(self, samples, *, sample_rate: int = 16_000) -> list[float]:
        del sample_rate
        self.calls += 1
        return list(samples)


class _DummySTT:
    def transcribe(self, samples, *, sample_rate: int = 16_000) -> str:
        del samples, sample_rate
        return "hello"

    def stream(self, samples, *, sample_rate: int = 16_000):
        del samples, sample_rate
        yield TranscriptSegment(text="hello", start_s=0.0, end_s=0.1)


def test_voice_loop_runs_anc_on_every_frame() -> None:
    anc = _RecordingAnc()
    loop = VoiceLoop(
        wake_listener=None,
        endpointer=Endpointer(
            EnergyVad(threshold_rms=0.02),
            sample_rate=16_000,
            min_speech_ms=64,
            silence_ms=64,
        ),
        stt=_DummySTT(),
        responder=lambda text: f"ok: {text}",
        anc=anc,
        require_wake_word=False,
    )
    speech = [0.2] * 512
    silence = [0.0] * 512
    for frame in [speech, speech, silence, silence]:
        loop.process_frame(frame)
    assert anc.calls == 4


def test_create_noise_suppressor_and_config_defaults() -> None:
    assert create_noise_suppressor("none") is None
    assert isinstance(create_noise_suppressor("spectral"), SpectralNoiseSuppressor)
    cfg = load_config()
    assert cfg.voice.anc_enabled is True
    assert cfg.voice.anc_backend == "spectral"
