"""Barge-in controller: VAD + speaker verification during TTS playback (P5-06)."""

from __future__ import annotations

from collections.abc import Sequence

from pydantic import BaseModel

from .playback import PlaybackController
from .speaker import SpeakerVerifier
from .vad import VadDetector


class BargeInEvent(BaseModel):
    """Emitted when owner speech interrupts active TTS playback."""

    triggered: bool
    speech_ms: float
    speaker_score: float | None = None
    buffered_audio: list[float]


class BargeInController:
    """Detects sustained owner speech during `SPEAKING` and flushes playback."""

    def __init__(
        self,
        *,
        vad: VadDetector,
        verifier: SpeakerVerifier | None = None,
        playback: PlaybackController | None = None,
        sample_rate: int = 16_000,
        min_speech_ms: int = 150,
        vad_threshold: float = 0.5,
    ) -> None:
        if sample_rate <= 0 or min_speech_ms <= 0:
            raise ValueError("sample_rate and min_speech_ms must be positive")
        self.vad = vad
        self.verifier = verifier
        self.playback = playback
        self.sample_rate = sample_rate
        self.min_speech_ms = min_speech_ms
        self.vad_threshold = vad_threshold
        self._min_samples = int(sample_rate * min_speech_ms / 1000)
        self._speech_buf: list[float] = []
        self._rejected_cooldown_frames = 0

    def reset(self) -> None:
        """Clear accumulated barge-in speech buffer."""
        self._speech_buf.clear()
        self._rejected_cooldown_frames = 0

    def process_frame(
        self,
        samples: Sequence[float],
        *,
        sample_rate: int | None = None,
    ) -> BargeInEvent | None:
        """Inspect one cleaned mic frame; return `BargeInEvent` on verified interrupt."""
        sr = self.sample_rate if sample_rate is None else sample_rate
        if self._rejected_cooldown_frames > 0:
            self._rejected_cooldown_frames -= 1
            return None

        if self.vad.probability(samples) < self.vad_threshold:
            self._speech_buf.clear()
            return None

        self._speech_buf.extend(float(x) for x in samples)
        if len(self._speech_buf) < self._min_samples:
            return None

        speech_ms = len(self._speech_buf) * 1000.0 / sr
        score: float | None = None
        if self.verifier is not None:
            res = self.verifier.verify(self._speech_buf, sample_rate=sr)
            score = res.score
            if not res.accepted:
                self._speech_buf.clear()
                self._rejected_cooldown_frames = 5
                return None

        audio = list(self._speech_buf)
        self._speech_buf.clear()
        if self.playback is not None:
            self.playback.stop_and_flush()
        return BargeInEvent(
            triggered=True,
            speech_ms=speech_ms,
            speaker_score=score,
            buffered_audio=audio,
        )
