"""Direct ONNX openWakeWord detector (`models/wakeword/Pixel.onnx`), listener, and tuner (P4-03)."""

from __future__ import annotations

import time
from collections import deque
from collections.abc import Sequence
from pathlib import Path
from typing import Any, Protocol, runtime_checkable

from pydantic import BaseModel

DEFAULT_WAKEWORD_MODEL = Path("models/wakeword/Pixel.onnx")
DEFAULT_MELSPEC_MODEL = Path("models/wakeword/melspectrogram.onnx")
DEFAULT_EMBEDDING_MODEL = Path("models/wakeword/embedding_model.onnx")


class WakeWordEvent(BaseModel):
    """Event emitted when the custom wake word crosses the configured threshold."""

    phrase: str
    score: float
    threshold: float


@runtime_checkable
class WakeWordDetector(Protocol):
    """Protocol returning wake-word confidence in `[0.0, 1.0]` for one PCM frame."""

    def score(self, samples: Sequence[float]) -> float: ...
    def reset(self) -> None: ...


class _DirectOnnxPipeline:
    """Runs `melspectrogram.onnx -> embedding_model.onnx -> <wakeword>.onnx` via onnxruntime."""

    def __init__(
        self,
        model_path: Path,
        melspec_path: Path,
        embedding_path: Path,
    ) -> None:
        import numpy as np
        import onnxruntime as ort

        self._np = np
        opts = ort.SessionOptions()
        opts.inter_op_num_threads = 1
        opts.intra_op_num_threads = 1
        providers = ["CPUExecutionProvider"]
        self._mel_sess = ort.InferenceSession(str(melspec_path), opts, providers=providers)
        self._emb_sess = ort.InferenceSession(str(embedding_path), opts, providers=providers)
        self._ww_sess = ort.InferenceSession(str(model_path), opts, providers=providers)
        self._mel_in = self._mel_sess.get_inputs()[0].name
        self._emb_in = self._emb_sess.get_inputs()[0].name
        self._ww_in = self._ww_sess.get_inputs()[0].name

        self._raw_buf = np.zeros(0, dtype=np.float32)
        self._mel_buf = np.full((76, 32), 2.0, dtype=np.float32)
        silence_emb = np.squeeze(
            self._emb_sess.run(
                None,
                {self._emb_in: self._mel_buf[np.newaxis, :, :, np.newaxis]},
            )[0]
        ).astype(np.float32)
        self._emb_buf: deque[Any] = deque(
            [silence_emb.copy() for _ in range(16)],
            maxlen=16,
        )

    def predict(self, frame_i16: Any) -> dict[str, float]:
        np = self._np
        chunk = np.asarray(frame_i16, dtype=np.float32)
        self._raw_buf = np.concatenate([self._raw_buf, chunk])

        # Process 1280-sample (80ms) chunks with 480-sample overlap (1760 samples -> 8 mel frames).
        last_score = 0.0
        while self._raw_buf.shape[0] >= 1280:
            step = self._raw_buf[:1280]
            self._raw_buf = self._raw_buf[1280:]
            if not hasattr(self, "_overlap"):
                self._overlap = np.zeros(480, dtype=np.float32)
            mel_chunk = np.concatenate([self._overlap, step])
            self._overlap = step[-480:].copy()
            mel_in = np.expand_dims(mel_chunk, axis=0)
            spec = self._mel_sess.run(None, {self._mel_in: mel_in})[0]
            spec = np.squeeze(spec)
            if spec.ndim == 1:
                spec = np.expand_dims(spec, axis=0)
            # Standard openWakeWord melspectrogram scaling, keeping the 8 frames for the 80ms step.
            spec = (spec / 10.0 + 2.0)[-8:]

            n_new = spec.shape[0]
            if n_new >= 76:
                self._mel_buf = spec[-76:]
            else:
                self._mel_buf = np.concatenate([self._mel_buf[n_new:], spec], axis=0)

            emb_in = self._mel_buf[np.newaxis, :, :, np.newaxis].astype(np.float32)
            emb = self._emb_sess.run(None, {self._emb_in: emb_in})[0]
            self._emb_buf.append(np.squeeze(emb).astype(np.float32))

            ww_in = np.stack(list(self._emb_buf), axis=0)[np.newaxis, :, :]
            out = self._ww_sess.run(None, {self._ww_in: ww_in})[0]
            last_score = float(np.squeeze(out))
        return {"Pixel": last_score}

    def reset(self) -> None:
        np = self._np
        self._raw_buf = np.zeros(0, dtype=np.float32)
        self._overlap = np.zeros(480, dtype=np.float32)
        self._mel_buf = np.full((76, 32), 2.0, dtype=np.float32)
        silence_emb = np.squeeze(
            self._emb_sess.run(
                None,
                {self._emb_in: self._mel_buf[np.newaxis, :, :, np.newaxis]},
            )[0]
        ).astype(np.float32)
        self._emb_buf = deque(
            [silence_emb.copy() for _ in range(16)],
            maxlen=16,
        )


class OpenWakeWordDetector:
    """Direct `onnxruntime` detector for openWakeWord-compatible `.onnx` models."""

    def __init__(
        self,
        model_path: str | Path = DEFAULT_WAKEWORD_MODEL,
        *,
        melspec_path: str | Path | None = None,
        embedding_path: str | Path | None = None,
        model: Any = None,
        phrase: str = "pixel",
    ) -> None:
        self.model_path = Path(model_path)
        self.melspec_path = (
            Path(melspec_path)
            if melspec_path is not None
            else self.model_path.parent / "melspectrogram.onnx"
        )
        self.embedding_path = (
            Path(embedding_path)
            if embedding_path is not None
            else self.model_path.parent / "embedding_model.onnx"
        )
        self.phrase = phrase
        self._model = model

    def _ensure_loaded(self) -> None:
        if self._model is not None:
            return
        for p in (self.model_path, self.melspec_path, self.embedding_path):
            if not p.is_file():
                raise FileNotFoundError(f"Required wake-word ONNX model not found: {p}")
        self._model = _DirectOnnxPipeline(
            self.model_path,
            self.melspec_path,
            self.embedding_path,
        )

    def score(self, samples: Sequence[float]) -> float:
        """Predict wake-word confidence from mono float32 samples in `[-1.0, 1.0]`."""
        self._ensure_loaded()
        if not samples:
            return 0.0
        pcm = [max(-32768, min(32767, int(s * 32767.0))) for s in samples]
        try:
            import numpy as np

            frame: Any = np.asarray(pcm, dtype=np.int16)
        except ImportError:
            frame = pcm
        preds = self._model.predict(frame)
        if not isinstance(preds, dict) or not preds:
            return 0.0
        return float(max(preds.values()))

    def reset(self) -> None:
        if self._model is not None and hasattr(self._model, "reset"):
            self._model.reset()


class WakeWordListener:
    """Applies threshold and cooldown gating to frame-level wake-word scores."""

    def __init__(
        self,
        detector: WakeWordDetector,
        *,
        phrase: str = "pixel",
        threshold: float = 0.5,
        cooldown_ms: int = 1500,
    ) -> None:
        self.detector = detector
        self.phrase = phrase
        self.threshold = threshold
        self.cooldown_s = cooldown_ms / 1000.0
        self._last_trigger = -1e9

    def process_frame(
        self,
        samples: Sequence[float],
        *,
        now: float | None = None,
    ) -> WakeWordEvent | None:
        """Return a `WakeWordEvent` if confidence meets `threshold` outside cooldown."""
        conf = self.detector.score(samples)
        if conf < self.threshold:
            return None
        ts = time.monotonic() if now is None else now
        if (ts - self._last_trigger) < self.cooldown_s:
            return None
        self._last_trigger = ts
        self.detector.reset()
        return WakeWordEvent(phrase=self.phrase, score=conf, threshold=self.threshold)


def tune_wakeword_threshold(
    positive_scores: Sequence[float],
    negative_scores: Sequence[float],
    *,
    target_fa_rate: float = 0.05,
) -> tuple[float, dict[str, float]]:
    """Pick the threshold maximizing recall while keeping false-accept rate <= `target_fa_rate`."""
    if not positive_scores:
        raise ValueError("positive_scores must not be empty")
    best_thresh = 0.5
    best_recall = -1.0
    best_fa = 1.0

    for step in range(5, 96):
        thresh = round(step / 100.0, 2)
        recall = sum(1 for s in positive_scores if s >= thresh) / len(positive_scores)
        fa_rate = (
            sum(1 for s in negative_scores if s >= thresh) / len(negative_scores)
            if negative_scores
            else 0.0
        )
        if fa_rate <= target_fa_rate and recall > best_recall:
            best_thresh = thresh
            best_recall = recall
            best_fa = fa_rate

    if best_recall < 0.0:
        best_thresh = 0.95
        best_recall = sum(1 for s in positive_scores if s >= best_thresh) / len(positive_scores)
        best_fa = (
            sum(1 for s in negative_scores if s >= best_thresh) / len(negative_scores)
            if negative_scores
            else 0.0
        )

    return best_thresh, {"recall": best_recall, "fa_rate": best_fa}
