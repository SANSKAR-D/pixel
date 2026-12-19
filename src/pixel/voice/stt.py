"""Streaming speech-to-text backed by `faster-whisper` (small int8, P4-04)."""

from __future__ import annotations

from collections.abc import Iterator, Sequence
from typing import Any, Protocol, runtime_checkable

from pydantic import BaseModel


class TranscriptSegment(BaseModel):
    """Single transcribed audio segment."""

    text: str
    start: float = 0.0
    end: float = 0.0
    is_final: bool = True


@runtime_checkable
class SpeechToText(Protocol):
    """Protocol for local speech-to-text transcription."""

    def stream(
        self,
        samples: Sequence[float],
        *,
        sample_rate: int = 16_000,
    ) -> Iterator[TranscriptSegment]: ...

    def transcribe(
        self,
        samples: Sequence[float],
        *,
        sample_rate: int = 16_000,
    ) -> str: ...


class FasterWhisperSTT:
    """Lazy wrapper around `faster_whisper.WhisperModel` (GPU int8 with CPU fallback)."""

    def __init__(
        self,
        model_size: str = "small",
        *,
        device: str = "cuda",
        compute_type: str = "int8",
        language: str | None = "en",
        model: Any = None,
    ) -> None:
        self.model_size = model_size
        self.device = device
        self.compute_type = compute_type
        self.language = language
        self._model = model

    def _ensure_loaded(self) -> None:
        if self._model is not None:
            return
        try:
            from faster_whisper import WhisperModel
        except ImportError as exc:
            raise RuntimeError(
                "faster-whisper is not installed. Install with: uv pip install faster-whisper"
            ) from exc
        try:
            self._model = WhisperModel(
                self.model_size,
                device=self.device,
                compute_type=self.compute_type,
            )
        except Exception:
            if self.device != "cpu":
                self._model = WhisperModel(self.model_size, device="cpu", compute_type="int8")
                self.device = "cpu"
                self.compute_type = "int8"
            else:
                raise

    def stream(
        self,
        samples: Sequence[float],
        *,
        sample_rate: int = 16_000,
    ) -> Iterator[TranscriptSegment]:
        """Yield `TranscriptSegment` items as faster-whisper decodes `samples`."""
        del sample_rate
        if not samples:
            return
        self._ensure_loaded()
        import numpy as np

        audio = np.asarray(samples, dtype=np.float32)
        segments, _info = self._model.transcribe(
            audio,
            language=self.language,
            vad_filter=False,
        )
        for seg in segments:
            text = str(getattr(seg, "text", "")).strip()
            if not text:
                continue
            yield TranscriptSegment(
                text=text,
                start=float(getattr(seg, "start", 0.0)),
                end=float(getattr(seg, "end", 0.0)),
                is_final=True,
            )

    def transcribe(
        self,
        samples: Sequence[float],
        *,
        sample_rate: int = 16_000,
    ) -> str:
        """Transcribe `samples` and return the combined text."""
        return " ".join(seg.text for seg in self.stream(samples, sample_rate=sample_rate)).strip()
