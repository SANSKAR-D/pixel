"""Active Noise Cancellation (ANC) for the local audio capture chain (P5-02)."""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any, Literal, Protocol, runtime_checkable

import numpy as np

from .audio import AudioInput

AncBackend = Literal["spectral", "rnnoise", "none"]


@runtime_checkable
class NoiseSuppressor(Protocol):
    """Protocol for single-channel frame-level noise suppressors."""

    def suppress(self, samples: Sequence[float], *, sample_rate: int = 16_000) -> list[float]: ...
    def reset(self) -> None: ...


class SpectralNoiseSuppressor:
    """Pure-numpy Wiener / spectral-gating noise suppressor.

    Estimates the stationary background noise PSD from low-energy frames using
    an asymmetric EMA and applies a smoothed Wiener gain per frequency bin.
    Zero native dependencies and zero algorithmic lookahead latency.
    """

    def __init__(
        self,
        *,
        noise_ema: float = 0.92,
        gain_ema: float = 0.5,
        over_subtraction: float = 1.5,
        gain_floor: float = 0.1,
        speech_ratio: float = 2.5,
    ) -> None:
        if not 0.0 < gain_floor <= 1.0:
            raise ValueError("gain_floor must be in (0, 1]")
        self.noise_ema = noise_ema
        self.gain_ema = gain_ema
        self.over_subtraction = over_subtraction
        self.gain_floor = gain_floor
        self.speech_ratio = speech_ratio
        self._noise_psd: np.ndarray | None = None
        self._prev_gain: np.ndarray | None = None

    def reset(self) -> None:
        self._noise_psd = None
        self._prev_gain = None

    def suppress(self, samples: Sequence[float], *, sample_rate: int = 16_000) -> list[float]:
        del sample_rate
        x = np.asarray(samples, dtype=np.float32)
        n = x.size
        if n < 4:
            return x.tolist()

        spec = np.fft.rfft(x)
        mag_sq = (spec.real * spec.real + spec.imag * spec.imag).astype(np.float32)

        if self._noise_psd is None or self._noise_psd.size != mag_sq.size:
            self._noise_psd = mag_sq.copy()
            self._prev_gain = np.full(mag_sq.size, self.gain_floor, dtype=np.float32)
        else:
            # Update noise floor faster when frame energy is near/below current noise estimate.
            frame_energy = float(np.mean(mag_sq))
            noise_energy = float(np.mean(self._noise_psd)) + 1e-12
            if frame_energy <= self.speech_ratio * noise_energy:
                alpha = self.noise_ema
                self._noise_psd = alpha * self._noise_psd + (1.0 - alpha) * mag_sq
            else:
                # Slowly track upward drift during long speech without absorbing speech peaks.
                self._noise_psd = np.minimum(
                    self._noise_psd * 1.005,
                    0.995 * self._noise_psd + 0.005 * mag_sq,
                )

        # Wiener gain with over-subtraction and floor.
        clean_est = np.maximum(mag_sq - self.over_subtraction * self._noise_psd, 0.0)
        gain = clean_est / (mag_sq + 1e-12)
        gain = np.clip(gain, self.gain_floor, 1.0).astype(np.float32)

        # Smooth across neighboring bins to reduce musical noise.
        if gain.size >= 3:
            kernel = np.array([0.2, 0.6, 0.2], dtype=np.float32)
            gain = np.convolve(gain, kernel, mode="same").astype(np.float32)

        if self._prev_gain is not None and self._prev_gain.size == gain.size:
            gain = self.gain_ema * self._prev_gain + (1.0 - self.gain_ema) * gain
        self._prev_gain = gain

        y = np.fft.irfft(spec * gain, n=n).astype(np.float32)
        return np.clip(y, -1.0, 1.0).tolist()


class RNNoiseSuppressor:
    """Optional `pyrnnoise` wrapper (requires `pyrnnoise` installed)."""

    def __init__(self) -> None:
        self._denoiser: Any = None

    def _ensure_loaded(self) -> Any:
        if self._denoiser is None:
            try:
                from pyrnnoise import RNNoise
            except ImportError as exc:
                raise RuntimeError(
                    "pyrnnoise is not installed; use anc_backend='spectral' or install pyrnnoise"
                ) from exc
            self._denoiser = RNNoise(sample_rate=48_000)
        return self._denoiser

    def reset(self) -> None:
        self._denoiser = None

    def suppress(self, samples: Sequence[float], *, sample_rate: int = 16_000) -> list[float]:
        denoiser = self._ensure_loaded()
        arr = np.asarray(samples, dtype=np.float32)
        if arr.size == 0:
            return []
        pcm = np.clip(arr * 32767.0, -32768.0, 32767.0).astype(np.int16)
        chunks = [frame for _prob, frame in denoiser.process_chunk(pcm, sample_rate=sample_rate)]
        if not chunks:
            return arr.tolist()
        out = np.concatenate(chunks).astype(np.float32) / 32767.0
        return out[: arr.size].tolist()


class NoiseSuppressedInput:
    """`AudioInput` decorator that applies a `NoiseSuppressor` to captured frames."""

    def __init__(
        self,
        source: AudioInput,
        suppressor: NoiseSuppressor,
        *,
        sample_rate: int = 16_000,
    ) -> None:
        self.source = source
        self.suppressor = suppressor
        self.sample_rate = sample_rate

    def start(self) -> None:
        self.suppressor.reset()
        self.source.start()

    def read(self, timeout: float | None = None) -> list[float] | None:
        frame = self.source.read(timeout=timeout)
        if frame is None:
            return None
        return self.suppressor.suppress(frame, sample_rate=self.sample_rate)

    def stop(self) -> None:
        self.source.stop()

    def __enter__(self) -> NoiseSuppressedInput:
        self.start()
        return self

    def __exit__(self, *_exc: object) -> None:
        self.stop()


def create_noise_suppressor(backend: AncBackend = "spectral") -> NoiseSuppressor | None:
    """Instantiate a configured `NoiseSuppressor` backend, or `None` when disabled."""
    if backend == "none":
        return None
    if backend == "spectral":
        return SpectralNoiseSuppressor()
    if backend == "rnnoise":
        return RNNoiseSuppressor()
    raise ValueError(f"Unknown ANC backend: {backend!r}")
