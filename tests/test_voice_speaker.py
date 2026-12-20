"""Tests for speaker embedding extraction and enrollment (P5-04)."""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pytest

from pixel.config import load_config
from pixel.voice import (
    SpeakerVerifier,
    SpectralSpeakerEmbedder,
    cosine_similarity,
    create_speaker_embedder,
    enroll_speaker,
    load_speaker_embedding,
    tune_speaker_threshold,
)


def _synth_voice(f0: float, duration_s: float = 2.0, sr: int = 16_000) -> list[float]:
    t = np.arange(int(duration_s * sr), dtype=np.float32) / sr
    sig = (
        0.5 * np.sin(2.0 * np.pi * f0 * t)
        + 0.3 * np.sin(2.0 * np.pi * 2.0 * f0 * t)
        + 0.15 * np.sin(2.0 * np.pi * 3.0 * f0 * t)
    )
    return (0.4 * sig).astype(np.float32).tolist()


class _FakeMic:
    def __init__(self, frames: list[list[float]]) -> None:
        self._frames = list(frames)

    def start(self) -> None:
        pass

    def read(self, timeout: float | None = None) -> list[float] | None:
        del timeout
        return self._frames.pop(0) if self._frames else None

    def stop(self) -> None:
        pass

    def __enter__(self) -> _FakeMic:
        return self

    def __exit__(self, *_: object) -> None:
        pass


def test_spectral_speaker_embedder_normalizes_and_separates_speakers() -> None:
    embedder = SpectralSpeakerEmbedder()
    spk_a1 = embedder.embed(_synth_voice(125.0))
    spk_a2 = embedder.embed(_synth_voice(130.0))
    spk_b = embedder.embed(_synth_voice(420.0))

    assert np.isclose(np.linalg.norm(spk_a1), 1.0, atol=1e-4)
    sim_same = cosine_similarity(spk_a1, spk_a2)
    sim_diff = cosine_similarity(spk_a1, spk_b)
    assert sim_same > sim_diff


def test_enroll_and_load_speaker_embedding(tmp_path: Path) -> None:
    speech = _synth_voice(140.0, duration_s=3.5)
    silence = [0.0] * 512
    frames = [silence] * 10 + [speech[i : i + 512] for i in range(0, len(speech), 512)]
    mic = _FakeMic(frames)
    out_file = tmp_path / "speaker" / "owner.npy"

    emb, saved_path = enroll_speaker(
        mic,
        duration_s=5.0,
        output_path=out_file,
        min_voiced_s=2.0,
    )
    assert saved_path == out_file
    assert out_file.exists()
    assert np.isclose(np.linalg.norm(emb), 1.0, atol=1e-4)

    loaded = load_speaker_embedding(out_file)
    assert np.allclose(emb, loaded, atol=1e-5)


def test_enroll_speaker_validation_and_missing_file(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="duration_s"):
        enroll_speaker(_FakeMic([]), duration_s=1.0, output_path=tmp_path / "x.npy")

    with pytest.raises(ValueError, match="Captured only"):
        enroll_speaker(
            _FakeMic([[0.0] * 512] * 20),
            duration_s=5.0,
            output_path=tmp_path / "x.npy",
        )

    with pytest.raises(FileNotFoundError):
        load_speaker_embedding(tmp_path / "missing.npy")


def test_create_speaker_embedder_and_config_defaults(tmp_path: Path) -> None:
    assert isinstance(create_speaker_embedder(None), SpectralSpeakerEmbedder)
    assert isinstance(create_speaker_embedder(tmp_path / "none.onnx"), SpectralSpeakerEmbedder)
    cfg = load_config()
    assert cfg.voice.speaker_embedding_path == "~/.pixel/speaker/owner.npy"
    assert cfg.voice.speaker_model_path is None
    assert cfg.voice.speaker_verify_threshold == 0.65


def test_speaker_verifier_and_roc_threshold_tuning(tmp_path: Path) -> None:
    embedder = SpectralSpeakerEmbedder()
    owner_clips = [_synth_voice(f0, duration_s=1.5) for f0 in (122.0, 125.0, 128.0, 130.0, 132.0)]
    impostor_clips = [
        _synth_voice(f0, duration_s=1.5) for f0 in (310.0, 340.0, 380.0, 420.0, 460.0)
    ]

    frames = [owner_clips[0][i : i + 512] for i in range(0, len(owner_clips[0]), 512)]
    out_file = tmp_path / "owner.npy"
    enroll_speaker(
        _FakeMic(frames * 3),
        duration_s=5.0,
        embedder=embedder,
        output_path=out_file,
    )

    verifier = SpeakerVerifier.from_file(out_file, embedder=embedder, threshold=0.85)
    owner_scores = [verifier.verify(c).score for c in owner_clips]
    impostor_scores = [verifier.verify(c).score for c in impostor_clips]

    roc = tune_speaker_threshold(owner_scores, impostor_scores, target_max_fpr=0.05)
    assert roc.fpr <= 0.05
    assert roc.tpr >= 0.95

    tuned_verifier = SpeakerVerifier.from_file(out_file, embedder=embedder, threshold=roc.threshold)
    assert tuned_verifier.verify(owner_clips[1]).accepted is True
    assert tuned_verifier.verify(impostor_clips[0]).accepted is False

    with pytest.raises(ValueError, match="non-empty"):
        tune_speaker_threshold([], impostor_scores)
