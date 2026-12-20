"""Acoustic Echo Cancellation (AEC) with TTS playback reference (P5-03)."""

from __future__ import annotations

import math
import threading
from collections import deque
from collections.abc import Sequence
from typing import Protocol, runtime_checkable

import numpy as np


@runtime_checkable
class EchoCanceller(Protocol):
    """Protocol for single-channel acoustic echo cancellers."""

    def cancel(
        self,
        mic_samples: Sequence[float],
        ref_samples: Sequence[float] | None = None,
        *,
        sample_rate: int = 16_000,
    ) -> list[float]: ...

    def reset(self) -> None: ...


class PlaybackReferenceBuffer:
    """Thread-safe FIFO ring buffer holding TTS playback resampled to mic rate."""

    def __init__(self, *, target_sample_rate: int = 16_000, max_seconds: float = 10.0) -> None:
        if target_sample_rate <= 0 or max_seconds <= 0:
            raise ValueError("target_sample_rate and max_seconds must be positive")
        self.target_sample_rate = target_sample_rate
        self._max_samples = int(target_sample_rate * max_seconds)
        self._buf: deque[float] = deque(maxlen=self._max_samples)
        self._lock = threading.Lock()

    def push(self, samples: Sequence[float], *, sample_rate: int = 24_000) -> None:
        """Resample `samples` to `target_sample_rate` and append to the reference buffer."""
        arr = np.asarray(samples, dtype=np.float32)
        if arr.size == 0 or sample_rate <= 0:
            return
        if sample_rate != self.target_sample_rate:
            out_len = max(1, int(round(arr.size * self.target_sample_rate / sample_rate)))
            src_x = np.linspace(0.0, 1.0, arr.size, endpoint=False)
            dst_x = np.linspace(0.0, 1.0, out_len, endpoint=False)
            arr = np.interp(dst_x, src_x, arr).astype(np.float32)
        with self._lock:
            self._buf.extend(arr.tolist())

    def pop_frame(self, n_samples: int) -> list[float]:
        """Pop `n_samples` from the reference buffer, zero-padding if insufficient."""
        if n_samples <= 0:
            return []
        with self._lock:
            avail = min(n_samples, len(self._buf))
            out = [self._buf.popleft() for _ in range(avail)]
        if avail < n_samples:
            out.extend([0.0] * (n_samples - avail))
        return out

    def clear(self) -> None:
        """Discard all queued reference samples (called on playback stop/flush)."""
        with self._lock:
            self._buf.clear()

    def __len__(self) -> int:
        with self._lock:
            return len(self._buf)


class NlmsEchoCanceller:
    """Pure-numpy NLMS adaptive echo canceller with FFT delay alignment & spectral post-filter."""

    def __init__(
        self,
        *,
        taps: int = 128,
        mu: float = 0.25,
        eps: float = 1e-6,
        ref_silence_threshold: float = 1e-4,
        double_talk_ratio: float = 2.0,
        max_delay_ms: float = 500.0,
    ) -> None:
        if taps <= 0 or not 0.0 < mu <= 2.0:
            raise ValueError("taps must be > 0 and mu must be in (0, 2]")
        self.taps = taps
        self.mu = mu
        self.eps = eps
        self.ref_silence_threshold = ref_silence_threshold
        self.double_talk_ratio = double_talk_ratio
        self.max_delay_ms = max_delay_ms
        self._weights = np.zeros(taps, dtype=np.float32)
        self._ref_hist = np.zeros(taps - 1, dtype=np.float32)
        self._delay_samples = 0
        self._corr_win = 4096
        self._ref_ring = np.zeros(0, dtype=np.float32)
        self._mic_ring = np.zeros(0, dtype=np.float32)
        self._frames_since_lag = 0
        self._echo_gain_est = 0.0

    def reset(self) -> None:
        self._weights.fill(0.0)
        self._ref_hist.fill(0.0)
        self._delay_samples = 0
        self._ref_ring = np.zeros(0, dtype=np.float32)
        self._mic_ring = np.zeros(0, dtype=np.float32)
        self._frames_since_lag = 0
        self._echo_gain_est = 0.0

    def _update_delay_estimate(self, sample_rate: int) -> None:
        max_delay = max(0, int(sample_rate * self.max_delay_ms / 1000.0))
        win = self._corr_win
        if self._mic_ring.size < win or self._ref_ring.size < win + max_delay:
            return
        m = self._mic_ring[-win:]
        r = self._ref_ring[-(win + max_delay) :]
        m_energy = float(np.dot(m, m))
        if m_energy < 1e-7:
            return

        # Raw cross-correlation accurately finds both speech and broadband echo lag.
        n_fft = 1 << (r.size + win - 1).bit_length()
        cc = np.fft.irfft(
            np.fft.rfft(r, n_fft) * np.conj(np.fft.rfft(m, n_fft)),
            n_fft,
        )
        scores = np.array(
            [abs(float(cc[max_delay - d])) for d in range(max_delay + 1)],
            dtype=np.float32,
        )
        best_d = int(np.argmax(scores))
        seg = r[max_delay - best_d : max_delay - best_d + win]
        denom = math.sqrt(m_energy * float(np.dot(seg, seg)) + 1e-12)
        if scores[best_d] / denom >= 0.2:
            new_delay = max(0, best_d - min(16, self.taps // 4))
            if abs(new_delay - self._delay_samples) > 32:
                self._weights.fill(0.0)
                self._delay_samples = new_delay

    def cancel(
        self,
        mic_samples: Sequence[float],
        ref_samples: Sequence[float] | None = None,
        *,
        sample_rate: int = 16_000,
    ) -> list[float]:
        mic = np.asarray(mic_samples, dtype=np.float32)
        n = mic.size
        if n == 0:
            return []
        if ref_samples is None or len(ref_samples) == 0:
            return mic.tolist()

        raw_ref = np.asarray(ref_samples, dtype=np.float32)
        if raw_ref.size < n:
            raw_ref = np.pad(raw_ref, (0, n - raw_ref.size))
        elif raw_ref.size > n:
            raw_ref = raw_ref[:n]

        max_keep = self._corr_win + max(1, int(sample_rate * self.max_delay_ms / 1000.0)) + n
        self._ref_ring = np.concatenate([self._ref_ring, raw_ref])[-max_keep:]
        self._mic_ring = np.concatenate([self._mic_ring, mic])[-self._corr_win :]

        self._frames_since_lag += 1
        if self._frames_since_lag >= 8:
            self._frames_since_lag = 0
            self._update_delay_estimate(sample_rate)

        if self._delay_samples > 0 and self._ref_ring.size >= n + self._delay_samples:
            start = self._ref_ring.size - n - self._delay_samples
            ref = self._ref_ring[start : start + n]
        else:
            ref = raw_ref

        if float(np.max(np.abs(ref))) < self.ref_silence_threshold:
            combined = np.concatenate([self._ref_hist, ref])
            if self.taps > 1:
                self._ref_hist = combined[-(self.taps - 1) :].copy()
            return mic.tolist()

        x_full = np.concatenate([self._ref_hist, ref])
        w = self._weights
        out = np.empty(n, dtype=np.float32)
        taps = self.taps
        mu = self.mu
        eps = self.eps
        dtd_ratio = self.double_talk_ratio

        for i in range(n):
            x_vec = x_full[i : i + taps][::-1]
            y_hat = float(np.dot(w, x_vec))
            err = float(mic[i]) - y_hat
            out[i] = err

            x_energy = float(np.dot(x_vec, x_vec))
            if abs(float(mic[i])) <= dtd_ratio * (abs(y_hat) + 0.02):
                step = (mu / (x_energy + eps)) * err
                w += step * x_vec

        if taps > 1:
            self._ref_hist = x_full[-(taps - 1) :].copy()

        # Divergence guard: never let NLMS amplify the signal over raw mic.
        mic_energy = float(np.dot(mic, mic))
        out_energy = float(np.dot(out, out))
        if out_energy > mic_energy * 1.02:
            w *= 0.5
            out = mic.copy()

        # Spectral echo post-filter only when NLMS left residual echo (avoids frame-edge artifacts).
        ref_energy = float(np.dot(ref, ref))
        if n >= 16 and ref_energy > 1e-8 and out_energy > 0.25 * mic_energy:
            ratio = min(1.0, math.sqrt(mic_energy / (ref_energy + 1e-12)))
            self._echo_gain_est = 0.85 * self._echo_gain_est + 0.15 * ratio
            out_spec = np.fft.rfft(out)
            ref_spec = np.fft.rfft(ref)
            out_psd = out_spec.real**2 + out_spec.imag**2
            echo_psd = (self._echo_gain_est**2) * (ref_spec.real**2 + ref_spec.imag**2)
            gain = np.maximum(out_psd - 1.2 * echo_psd, 0.0) / (out_psd + 1e-12)
            gain = np.clip(gain, 0.12, 1.0).astype(np.float32)
            out = np.fft.irfft(out_spec * gain, n=n).astype(np.float32)

        return np.clip(out, -1.0, 1.0).tolist()


def create_echo_canceller(
    *,
    enabled: bool = True,
    taps: int = 128,
    mu: float = 0.5,
) -> EchoCanceller | None:
    """Instantiate an `NlmsEchoCanceller` when enabled, else `None`."""
    if not enabled:
        return None
    return NlmsEchoCanceller(taps=taps, mu=mu)
