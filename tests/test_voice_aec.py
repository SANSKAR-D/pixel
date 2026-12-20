"""Tests for Acoustic Echo Cancellation (AEC) with TTS playback reference (P5-03)."""

from __future__ import annotations

import math
import time

import numpy as np

from pixel.config import load_config
from pixel.voice import (
    Endpointer,
    EnergyVad,
    NlmsEchoCanceller,
    PlaybackController,
    PlaybackReferenceBuffer,
    TranscriptSegment,
    VoiceLoop,
    create_echo_canceller,
)


def _rms(arr: np.ndarray) -> float:
    return float(np.sqrt(np.mean(np.square(arr))))


def test_playback_reference_buffer_resamples_and_clears() -> None:
    buf = PlaybackReferenceBuffer(target_sample_rate=16_000, max_seconds=2.0)
    # 0.1 s at 24 kHz -> 2400 samples -> 1600 samples at 16 kHz.
    samples_24k = [0.25] * 2400
    buf.push(samples_24k, sample_rate=24_000)
    assert len(buf) == 1600

    frame = buf.pop_frame(512)
    assert len(frame) == 512
    assert np.allclose(frame, 0.25, atol=1e-4)

    buf.clear()
    assert len(buf) == 0
    assert buf.pop_frame(512) == [0.0] * 512


def test_nlms_echo_canceller_achieves_high_erle_on_room_echo() -> None:
    rng = np.random.default_rng(123)
    n_samples = 16_000
    ref = rng.uniform(-0.5, 0.5, n_samples).astype(np.float32)

    # Simulated 20-tap room impulse response (delayed + attenuated reflections).
    rir = np.zeros(24, dtype=np.float32)
    rir[5] = 0.55
    rir[11] = -0.25
    rir[19] = 0.12
    echo = np.convolve(ref, rir)[:n_samples].astype(np.float32)

    aec = NlmsEchoCanceller(taps=64, mu=0.6)
    cleaned_chunks: list[np.ndarray] = []
    for start in range(0, n_samples, 512):
        end = start + 512
        out = aec.cancel(echo[start:end], ref[start:end])
        cleaned_chunks.append(np.asarray(out, dtype=np.float32))
    cleaned = np.concatenate(cleaned_chunks)

    # Measure ERLE on the second half after filter convergence.
    echo_tail = _rms(echo[n_samples // 2 :])
    residual_tail = _rms(cleaned[n_samples // 2 :])
    erle_db = 20.0 * math.log10((echo_tail + 1e-9) / (residual_tail + 1e-9))
    assert erle_db >= 20.0


def test_nlms_double_talk_and_silent_reference_passthrough() -> None:
    aec = NlmsEchoCanceller(taps=64, mu=0.5)
    mic = [0.2, -0.3, 0.1, 0.4] * 128
    assert aec.cancel(mic, [0.0] * 512) == np.asarray(mic, dtype=np.float32).tolist()

    # Converge on echo first, then add near-end speech tone.
    rng = np.random.default_rng(9)
    ref = rng.uniform(-0.4, 0.4, 8192).astype(np.float32)
    rir = np.zeros(16, dtype=np.float32)
    rir[4] = 0.5
    echo = np.convolve(ref, rir)[:8192].astype(np.float32)
    for start in range(0, 8192, 512):
        aec.cancel(echo[start : start + 512], ref[start : start + 512])

    t = np.arange(512, dtype=np.float32) / 16_000.0
    near_speech = (0.4 * np.sin(2.0 * np.pi * 500.0 * t)).astype(np.float32)
    ref_seg = rng.uniform(-0.4, 0.4, 512).astype(np.float32)
    echo_seg = np.convolve(ref_seg, rir)[:512].astype(np.float32)
    out = np.asarray(aec.cancel(echo_seg + near_speech, ref_seg), dtype=np.float32)
    assert _rms(out) > 0.7 * _rms(near_speech)


class _DummyOutput:
    def __init__(self) -> None:
        self.played: list[tuple[list[float], int]] = []
        self.stopped = False

    def play(self, samples, sample_rate: int = 16_000) -> None:
        self.played.append((list(samples), sample_rate))

    def stop(self) -> None:
        self.stopped = True


def test_playback_controller_feeds_and_clears_reference_buffer() -> None:
    ref_buf = PlaybackReferenceBuffer(target_sample_rate=16_000)
    out = _DummyOutput()
    with PlaybackController(out, reference_buffer=ref_buf) as ctrl:
        ctrl.enqueue([0.3] * 2400, sample_rate=24_000)
        deadline = time.monotonic() + 2.0
        while len(ref_buf) == 0 and time.monotonic() < deadline:
            time.sleep(0.01)
        assert len(ref_buf) == 1600
        ctrl.stop_and_flush()
        assert len(ref_buf) == 0


class _DummySTT:
    def transcribe(self, samples, *, sample_rate: int = 16_000) -> str:
        del samples, sample_rate
        return "hi"

    def stream(self, samples, *, sample_rate: int = 16_000):
        del samples, sample_rate
        yield TranscriptSegment(text="hi", start_s=0.0, end_s=0.1)


def test_voice_loop_uses_aec_and_config_defaults() -> None:
    ref_buf = PlaybackReferenceBuffer(target_sample_rate=16_000)
    ref_buf.push([0.1] * 512, sample_rate=16_000)
    aec = create_echo_canceller(enabled=True, taps=64, mu=0.5)
    assert aec is not None

    loop = VoiceLoop(
        wake_listener=None,
        endpointer=Endpointer(EnergyVad(threshold_rms=0.02), sample_rate=16_000),
        stt=_DummySTT(),
        responder=lambda text: text,
        aec=aec,
        aec_reference=ref_buf,
        require_wake_word=False,
    )
    loop.process_frame([0.05] * 512)
    assert len(ref_buf) == 0

    assert create_echo_canceller(enabled=False) is None
    cfg = load_config()
    assert cfg.voice.aec_enabled is True
    assert cfg.voice.aec_taps == 128
    assert cfg.voice.aec_mu == 0.5


def test_nlms_bulk_delay_alignment_handles_driver_latency() -> None:
    rng = np.random.default_rng(99)
    n_samples = 32_000  # 2.0 s
    ref = rng.uniform(-0.5, 0.5, n_samples).astype(np.float32)

    # Simulate 80 ms (1280 samples) OS audio buffer delay + 10-tap room echo.
    delay = 1280
    rir = np.zeros(delay + 12, dtype=np.float32)
    rir[delay + 2] = 0.5
    rir[delay + 7] = -0.2
    echo = np.convolve(ref, rir)[:n_samples].astype(np.float32)

    aec = NlmsEchoCanceller(taps=128, mu=0.5)
    cleaned_chunks: list[np.ndarray] = []
    for start in range(0, n_samples, 512):
        end = start + 512
        out = aec.cancel(echo[start:end], ref[start:end], sample_rate=16_000)
        cleaned_chunks.append(np.asarray(out, dtype=np.float32))
    cleaned = np.concatenate(cleaned_chunks)

    echo_tail = _rms(echo[-8000:])
    residual_tail = _rms(cleaned[-8000:])
    erle_db = 20.0 * math.log10((echo_tail + 1e-9) / (residual_tail + 1e-9))
    assert aec._delay_samples > 1000
    assert erle_db >= 15.0
