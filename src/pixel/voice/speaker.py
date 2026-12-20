"""Speaker embedding extraction and enrollment script (P5-04)."""

from __future__ import annotations

import argparse
from collections.abc import Sequence
from pathlib import Path
from typing import Any, Protocol, runtime_checkable

import numpy as np
from pydantic import BaseModel

from .audio import AudioInput, SoundDeviceInput
from .vad import VadDetector

DEFAULT_SPEAKER_PATH = Path("~/.pixel/speaker/owner.npy")


def _l2_normalize(vec: np.ndarray) -> np.ndarray:
    norm = float(np.linalg.norm(vec))
    if norm <= 1e-12:
        return vec.astype(np.float32)
    return (vec / norm).astype(np.float32)


def cosine_similarity(a: Sequence[float] | np.ndarray, b: Sequence[float] | np.ndarray) -> float:
    """Compute cosine similarity in [-1.0, 1.0] between two embeddings."""
    va = np.asarray(a, dtype=np.float32)
    vb = np.asarray(b, dtype=np.float32)
    denom = float(np.linalg.norm(va) * np.linalg.norm(vb))
    if denom <= 1e-12:
        return 0.0
    return float(np.dot(va, vb) / denom)


def _mel_filterbank(sample_rate: int, n_fft: int, n_mels: int) -> np.ndarray:
    low_mel = 0.0
    high_mel = 2595.0 * np.log10(1.0 + (sample_rate / 2.0) / 700.0)
    mel_pts = np.linspace(low_mel, high_mel, n_mels + 2)
    hz_pts = 700.0 * (10.0 ** (mel_pts / 2595.0) - 1.0)
    bins = np.floor((n_fft + 1) * hz_pts / sample_rate).astype(int)
    fbank = np.zeros((n_mels, n_fft // 2 + 1), dtype=np.float32)
    for m in range(1, n_mels + 1):
        left, center, right = bins[m - 1], bins[m], bins[m + 1]
        if center > left:
            for k in range(left, center):
                fbank[m - 1, k] = (k - left) / (center - left)
        if right > center:
            for k in range(center, right):
                fbank[m - 1, k] = (right - k) / (right - center)
    return fbank


def compute_log_mel(
    samples: Sequence[float],
    *,
    sample_rate: int = 16_000,
    n_mels: int = 40,
    win_ms: float = 25.0,
    hop_ms: float = 10.0,
) -> np.ndarray:
    """Compute `(num_frames, n_mels)` log-mel features in pure numpy."""
    x = np.asarray(samples, dtype=np.float32)
    win_len = max(64, int(sample_rate * win_ms / 1000.0))
    hop_len = max(32, int(sample_rate * hop_ms / 1000.0))
    n_fft = 1 << (win_len - 1).bit_length()
    if x.size < win_len:
        x = np.pad(x, (0, win_len - x.size))

    # Pre-emphasis
    x_pre = np.append(x[0], x[1:] - 0.97 * x[:-1]).astype(np.float32)
    n_frames = 1 + (x_pre.size - win_len) // hop_len
    idx = np.arange(win_len)[None, :] + np.arange(n_frames)[:, None] * hop_len
    frames = x_pre[idx] * np.hanning(win_len).astype(np.float32)[None, :]
    power = (np.abs(np.fft.rfft(frames, n=n_fft)) ** 2).astype(np.float32)
    fbank = _mel_filterbank(sample_rate, n_fft, n_mels)
    mel = np.maximum(power @ fbank.T, 1e-10)
    return np.log(mel).astype(np.float32)


@runtime_checkable
class SpeakerEmbedder(Protocol):
    """Protocol for extracting L2-normalized speaker embeddings from audio."""

    def embed(self, samples: Sequence[float], *, sample_rate: int = 16_000) -> np.ndarray: ...


class SpectralSpeakerEmbedder:
    """Deterministic pure-numpy MFCC statistics embedder (drops C0 room/gain offset)."""

    def __init__(self, *, n_mels: int = 40, n_mfcc: int = 24) -> None:
        self.n_mels = n_mels
        self.n_mfcc = n_mfcc
        # Precompute DCT-II basis for coefficients 1..n_mfcc (skipping C0 DC/loudness).
        k = np.arange(1, n_mfcc + 1, dtype=np.float32)[:, None]
        n = np.arange(n_mels, dtype=np.float32)[None, :]
        self._dct_basis = (np.cos(np.pi * k * (n + 0.5) / n_mels) * np.sqrt(2.0 / n_mels)).astype(
            np.float32
        )

    def embed(self, samples: Sequence[float], *, sample_rate: int = 16_000) -> np.ndarray:
        mel = compute_log_mel(samples, sample_rate=sample_rate, n_mels=self.n_mels)
        mfcc = mel @ self._dct_basis.T
        mean = np.mean(mfcc, axis=0)
        std = np.std(mfcc, axis=0)
        vec = np.concatenate([mean, std]).astype(np.float32)
        return _l2_normalize(vec)


class OnnxSpeakerEmbedder:
    """ONNXRuntime ECAPA-TDNN / speaker-embedding wrapper."""

    def __init__(self, model_path: str | Path) -> None:
        self.model_path = Path(model_path)
        self._session: Any = None
        self._input_name: str = ""
        self._input_rank: int = 2

    def _ensure_loaded(self) -> Any:
        if self._session is None:
            if not self.model_path.exists():
                raise FileNotFoundError(f"Speaker model not found: {self.model_path}")
            import onnxruntime as ort

            self._session = ort.InferenceSession(
                str(self.model_path),
                providers=["CPUExecutionProvider"],
            )
            inp = self._session.get_inputs()[0]
            self._input_name = inp.name
            self._input_rank = len(inp.shape)
        return self._session

    def embed(self, samples: Sequence[float], *, sample_rate: int = 16_000) -> np.ndarray:
        sess = self._ensure_loaded()
        if self._input_rank == 3:
            feats = compute_log_mel(samples, sample_rate=sample_rate, n_mels=80)
            feats = feats - np.mean(feats, axis=0, keepdims=True)
            tensor = feats[None, :, :].astype(np.float32)
        else:
            arr = np.asarray(samples, dtype=np.float32)
            tensor = arr[None, :].astype(np.float32)
        out = sess.run(None, {self._input_name: tensor})[0]
        return _l2_normalize(np.asarray(out, dtype=np.float32).reshape(-1))


def create_speaker_embedder(model_path: str | Path | None = None) -> SpeakerEmbedder:
    """Return `OnnxSpeakerEmbedder` if `model_path` exists, else `SpectralSpeakerEmbedder`."""
    if model_path is not None and Path(model_path).expanduser().exists():
        return OnnxSpeakerEmbedder(Path(model_path).expanduser())
    return SpectralSpeakerEmbedder()


def enroll_speaker(
    mic: AudioInput,
    *,
    duration_s: float = 25.0,
    sample_rate: int = 16_000,
    frame_ms: int = 32,
    embedder: SpeakerEmbedder | None = None,
    output_path: Path | str = DEFAULT_SPEAKER_PATH,
    vad: VadDetector | None = None,
    min_voiced_s: float = 2.0,
    energy_gate_rms: float = 0.005,
) -> tuple[np.ndarray, Path]:
    """Record 20-30 s of owner speech, extract L2-normalized embedding, and save `.npy`."""
    if not 5.0 <= duration_s <= 60.0:
        raise ValueError("duration_s must be between 5.0 and 60.0 seconds")

    active_embedder = embedder if embedder is not None else SpectralSpeakerEmbedder()
    target_frames = max(1, int(round(duration_s * 1000.0 / frame_ms)))
    voiced: list[float] = []

    with mic:
        for _ in range(target_frames):
            frame = mic.read(timeout=1.0)
            if frame is None or not frame:
                continue
            arr = np.asarray(frame, dtype=np.float32)
            is_voiced = (
                vad.probability(frame) >= 0.5
                if vad is not None
                else float(np.sqrt(np.mean(np.square(arr)))) >= energy_gate_rms
            )
            if is_voiced:
                voiced.extend(arr.tolist())

    min_samples = int(min_voiced_s * sample_rate)
    if len(voiced) < min_samples:
        raise ValueError(
            f"Captured only {len(voiced) / sample_rate:.1f}s of speech; "
            f"need at least {min_voiced_s:.1f}s for enrollment"
        )

    # Average embeddings over overlapping 2.0 s windows (1.0 s hop) for robustness.
    win_samples = 2 * sample_rate
    hop_samples = sample_rate
    if len(voiced) <= win_samples:
        windows = [voiced]
    else:
        windows = [
            voiced[start : start + win_samples]
            for start in range(0, len(voiced) - win_samples + 1, hop_samples)
        ]

    embs = np.stack([active_embedder.embed(w, sample_rate=sample_rate) for w in windows], axis=0)
    owner_emb = _l2_normalize(np.mean(embs, axis=0))

    dest = Path(output_path).expanduser()
    dest.parent.mkdir(parents=True, exist_ok=True)
    np.save(dest, owner_emb)
    return owner_emb, dest


def load_speaker_embedding(path: Path | str = DEFAULT_SPEAKER_PATH) -> np.ndarray:
    """Load and L2-normalize an enrolled speaker embedding `.npy` file."""
    src = Path(path).expanduser()
    if not src.exists():
        raise FileNotFoundError(f"Enrolled speaker embedding not found: {src}")
    return _l2_normalize(np.load(src).astype(np.float32).reshape(-1))


class SpeakerVerificationResult(BaseModel):
    """Result of comparing an audio clip against the enrolled owner voiceprint."""

    accepted: bool
    score: float
    threshold: float


class RocTuningResult(BaseModel):
    """Optimal threshold and operating metrics from ROC sweep."""

    threshold: float
    tpr: float
    fpr: float
    eer: float


class SpeakerVerifier:
    """Verifies whether a speech clip matches the enrolled owner embedding."""

    def __init__(
        self,
        owner_embedding: Sequence[float] | np.ndarray,
        *,
        embedder: SpeakerEmbedder | None = None,
        threshold: float = 0.65,
    ) -> None:
        self.owner_embedding = _l2_normalize(np.asarray(owner_embedding, dtype=np.float32))
        self.embedder = embedder if embedder is not None else SpectralSpeakerEmbedder()
        self.threshold = threshold

    @classmethod
    def from_file(
        cls,
        path: Path | str = DEFAULT_SPEAKER_PATH,
        *,
        embedder: SpeakerEmbedder | None = None,
        threshold: float = 0.65,
    ) -> SpeakerVerifier:
        return cls(
            load_speaker_embedding(path),
            embedder=embedder,
            threshold=threshold,
        )

    def verify(
        self,
        samples: Sequence[float],
        *,
        sample_rate: int = 16_000,
        energy_gate_rms: float = 0.005,
    ) -> SpeakerVerificationResult:
        arr = np.asarray(samples, dtype=np.float32)
        frame_len = max(1, int(sample_rate * 0.032))
        voiced_chunks = [
            arr[i : i + frame_len]
            for i in range(0, arr.size, frame_len)
            if float(np.sqrt(np.mean(np.square(arr[i : i + frame_len])))) >= energy_gate_rms
        ]
        voiced = np.concatenate(voiced_chunks) if voiced_chunks else arr
        emb = self.embedder.embed(voiced, sample_rate=sample_rate)
        score = cosine_similarity(self.owner_embedding, emb)
        return SpeakerVerificationResult(
            accepted=score >= self.threshold,
            score=score,
            threshold=self.threshold,
        )


def tune_speaker_threshold(
    owner_scores: Sequence[float],
    impostor_scores: Sequence[float],
    *,
    target_max_fpr: float = 0.05,
) -> RocTuningResult:
    """Sweep ROC thresholds to maximize TPR while keeping FPR <= `target_max_fpr`."""
    if not owner_scores or not impostor_scores:
        raise ValueError("owner_scores and impostor_scores must be non-empty")

    pos = np.asarray(owner_scores, dtype=np.float32)
    neg = np.asarray(impostor_scores, dtype=np.float32)
    candidates = np.unique(np.concatenate([pos, neg]))
    # Include midpoints and a strict upper bound so FPR=0 is reachable.
    mids = (candidates[:-1] + candidates[1:]) / 2.0 if candidates.size > 1 else candidates
    thresholds = np.unique(np.concatenate([candidates, mids, [float(np.max(neg)) + 1e-4]]))

    best: RocTuningResult | None = None
    best_j: RocTuningResult | None = None
    min_eer = 1.0

    for thr in thresholds:
        t = float(thr)
        tpr = float(np.mean(pos >= t))
        fpr = float(np.mean(neg >= t))
        fnr = 1.0 - tpr
        min_eer = min(min_eer, 0.5 * (fpr + fnr) if abs(fpr - fnr) < 0.2 else max(fpr, fnr))

        cand = RocTuningResult(threshold=t, tpr=tpr, fpr=fpr, eer=min_eer)
        if fpr <= target_max_fpr:
            if best is None or (tpr, -fpr, t) > (best.tpr, -best.fpr, best.threshold):
                best = cand
        if best_j is None or (tpr - fpr, -fpr) > (best_j.tpr - best_j.fpr, -best_j.fpr):
            best_j = cand

    chosen = best if best is not None else best_j
    assert chosen is not None
    return chosen.model_copy(update={"eer": min_eer})


def main(argv: Sequence[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description="Enroll owner voiceprint for Pixel (P5-04)")
    parser.add_argument("--duration", type=float, default=25.0, help="Recording seconds (20-30s)")
    parser.add_argument("--output", type=str, default=str(DEFAULT_SPEAKER_PATH))
    parser.add_argument("--model", type=str, default=None, help="Optional ECAPA-TDNN ONNX path")
    parser.add_argument("--device", type=str, default=None, help="Input device index or name")
    parser.add_argument(
        "--verify",
        action="store_true",
        help="Verify a 3s live mic clip against the enrolled embedding instead of enrolling",
    )
    parser.add_argument("--threshold", type=float, default=0.65, help="Verify cosine threshold")
    args = parser.parse_args(argv)

    dev: int | str | None = args.device
    if isinstance(dev, str) and dev.isdigit():
        dev = int(dev)

    embedder = create_speaker_embedder(args.model)
    mic = SoundDeviceInput(sample_rate=16_000, frame_ms=32, device=dev)
    if args.verify:
        verifier = SpeakerVerifier.from_file(
            args.output,
            embedder=embedder,
            threshold=args.threshold,
        )
        print("Speak for 3s to verify against enrolled voiceprint...")
        clip: list[float] = []
        with mic:
            for _ in range(int(3.0 * 1000 / 32)):
                frame = mic.read(timeout=1.0)
                if frame:
                    clip.extend(frame)
        res = verifier.verify(clip, sample_rate=16_000)
        print(f"accepted={res.accepted} score={res.score:.4f} threshold={res.threshold:.2f}")
        return

    print(f"Speak naturally for {args.duration:.0f}s to enroll your voice...")
    emb, dest = enroll_speaker(
        mic,
        duration_s=args.duration,
        embedder=embedder,
        output_path=args.output,
    )
    print(f"Saved {emb.shape[0]}-dim speaker embedding to {dest}")


if __name__ == "__main__":
    main()
