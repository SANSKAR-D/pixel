"""Silero VAD wrapper, offline energy fallback, and speech Endpointer (P4-02)."""

from __future__ import annotations

import math
from collections.abc import Sequence
from pathlib import Path
from typing import Any, Literal, Protocol, runtime_checkable

from pydantic import BaseModel, Field

VadEventType = Literal["speech_start", "speech_chunk", "speech_end"]


class VadEvent(BaseModel):
    """Event emitted by `Endpointer` as audio frames are processed."""

    type: VadEventType
    audio: list[float] = Field(default_factory=list)
    speech_prob: float
    duration_ms: float = 0.0


@runtime_checkable
class VadDetector(Protocol):
    """Protocol returning speech probability in `[0.0, 1.0]` for one audio frame."""

    def probability(self, samples: Sequence[float]) -> float: ...
    def reset(self) -> None: ...


class EnergyVad:
    """Zero-dependency RMS energy VAD used for offline tests and fallback."""

    def __init__(self, *, threshold_rms: float = 0.02, scale: float = 20.0) -> None:
        self.threshold_rms = threshold_rms
        self.scale = scale

    def probability(self, samples: Sequence[float]) -> float:
        if len(samples) == 0:
            return 0.0
        rms = math.sqrt(sum(s * s for s in samples) / len(samples))
        if rms <= 0.0:
            return 0.0
        x = (rms - self.threshold_rms) * self.scale
        x = max(-20.0, min(20.0, x))
        return 1.0 / (1.0 + math.exp(-x))

    def reset(self) -> None:
        return None


class SileroVad:
    """Lazy wrapper around Silero VAD (`silero_vad` package or ONNX via `onnxruntime`)."""

    def __init__(
        self,
        *,
        sample_rate: int = 16_000,
        onnx_path: str | Path | None = None,
        model: Any = None,
    ) -> None:
        self.sample_rate = sample_rate
        self.onnx_path = Path(onnx_path) if onnx_path is not None else None
        self._model = model
        self._ort_session: Any = None
        self._state: Any = None

    def _ensure_loaded(self) -> None:
        if self._model is not None or self._ort_session is not None:
            return
        if self.onnx_path is not None:
            try:
                import onnxruntime as ort
            except ImportError as exc:
                raise RuntimeError(
                    "onnxruntime is not installed. Install with: uv sync --extra voice"
                ) from exc
            self._ort_session = ort.InferenceSession(str(self.onnx_path))
            return
        try:
            from silero_vad import load_silero_vad
        except ImportError as exc:
            raise RuntimeError(
                "silero-vad is not installed. Install it or pass EnergyVad for offline mode."
            ) from exc
        self._model = load_silero_vad()

    def probability(self, samples: Sequence[float]) -> float:
        self._ensure_loaded()
        if self._ort_session is not None:
            import numpy as np

            if self._state is None:
                self._state = np.zeros((2, 1, 128), dtype=np.float32)
            audio = np.asarray([samples], dtype=np.float32)
            sr = np.asarray(self.sample_rate, dtype=np.int64)
            out, self._state = self._ort_session.run(
                None,
                {"input": audio, "state": self._state, "sr": sr},
            )
            return float(out[0][0])

        import torch

        tensor = torch.tensor(list(samples), dtype=torch.float32)
        return float(self._model(tensor, self.sample_rate).item())

    def reset(self) -> None:
        self._state = None
        if self._model is not None and hasattr(self._model, "reset_states"):
            self._model.reset_states()


class Endpointer:
    """State machine turning frame-level VAD probabilities into start/chunk/end utterances."""

    def __init__(
        self,
        detector: VadDetector,
        *,
        sample_rate: int = 16_000,
        threshold: float = 0.5,
        min_speech_ms: int = 150,
        silence_ms: int = 600,
        max_utterance_ms: int = 15_000,
    ) -> None:
        self.detector = detector
        self.sample_rate = sample_rate
        self.threshold = threshold
        self.min_speech_ms = min_speech_ms
        self.silence_ms = silence_ms
        self.max_utterance_ms = max_utterance_ms

        self._speaking = False
        self._pending_speech: list[float] = []
        self._utterance: list[float] = []
        self._speech_ms = 0.0
        self._silence_ms = 0.0

    @property
    def is_speaking(self) -> bool:
        return self._speaking

    @property
    def silence_ms_elapsed(self) -> float:
        return self._silence_ms

    def utterance_tail(self, max_samples: int) -> list[float]:
        """Return up to the last `max_samples` of the active utterance."""
        if max_samples <= 0 or not self._utterance:
            return []
        return list(self._utterance[-max_samples:])

    def finalize(self) -> VadEvent | None:
        """Force-complete the active utterance and emit `speech_end`."""
        if not self._speaking:
            return None
        full_audio = list(self._utterance)
        total_ms = (len(full_audio) / self.sample_rate) * 1000.0 if self.sample_rate > 0 else 0.0
        self._speaking = False
        self._utterance.clear()
        self._pending_speech.clear()
        self._speech_ms = 0.0
        self._silence_ms = 0.0
        self.detector.reset()
        return VadEvent(
            type="speech_end",
            audio=full_audio,
            speech_prob=0.0,
            duration_ms=total_ms,
        )

    def _frame_ms(self, samples: Sequence[float]) -> float:
        return (len(samples) / self.sample_rate) * 1000.0 if self.sample_rate > 0 else 0.0

    def reset(self) -> None:
        self._speaking = False
        self._pending_speech.clear()
        self._utterance.clear()
        self._speech_ms = 0.0
        self._silence_ms = 0.0
        self.detector.reset()

    def process_frame(self, samples: Sequence[float]) -> list[VadEvent]:
        """Process one audio frame and return any triggered `VadEvent` objects."""
        if not samples:
            return []
        frame = [float(s) for s in samples]
        frame_ms = self._frame_ms(frame)
        prob = self.detector.probability(frame)
        is_speech = prob >= self.threshold
        events: list[VadEvent] = []

        if not self._speaking:
            if is_speech:
                self._pending_speech.extend(frame)
                self._speech_ms += frame_ms
                if self._speech_ms >= self.min_speech_ms:
                    self._speaking = True
                    self._utterance = list(self._pending_speech)
                    self._pending_speech.clear()
                    self._silence_ms = 0.0
                    events.append(
                        VadEvent(
                            type="speech_start",
                            audio=list(self._utterance),
                            speech_prob=prob,
                            duration_ms=self._speech_ms,
                        )
                    )
            else:
                self._pending_speech.clear()
                self._speech_ms = 0.0
            return events

        # Currently in SPEAKING state.
        self._utterance.extend(frame)
        total_ms = (len(self._utterance) / self.sample_rate) * 1000.0
        events.append(
            VadEvent(type="speech_chunk", audio=frame, speech_prob=prob, duration_ms=total_ms)
        )

        if is_speech:
            self._silence_ms = 0.0
        else:
            self._silence_ms += frame_ms

        if self._silence_ms >= self.silence_ms or total_ms >= self.max_utterance_ms:
            full_audio = list(self._utterance)
            self._speaking = False
            self._utterance.clear()
            self._pending_speech.clear()
            self._speech_ms = 0.0
            self._silence_ms = 0.0
            self.detector.reset()
            events.append(
                VadEvent(
                    type="speech_end",
                    audio=full_audio,
                    speech_prob=prob,
                    duration_ms=total_ms,
                )
            )
        return events
