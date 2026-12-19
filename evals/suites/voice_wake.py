"""Wake-word FA/miss evaluation and clip recording script (P4-09)."""

from __future__ import annotations

import argparse
import json
import struct
import wave
from pathlib import Path
from typing import Any

from pixel.voice import OpenWakeWordDetector, SoundDeviceInput, WakeWordDetector

DEFAULT_AUDIO_DIR = Path(__file__).resolve().parents[1] / "audio" / "wake"
DEFAULT_REPORT_PATH = Path(__file__).resolve().parents[1] / "reports" / "voice_wake_latest.json"


def read_wav_mono_f32(path: Path) -> tuple[list[float], int]:
    """Read a 16-bit PCM WAV file into mono float32 samples in `[-1.0, 1.0]`."""
    with wave.open(str(path), "rb") as wf:
        channels = wf.getnchannels()
        sampwidth = wf.getsampwidth()
        sample_rate = wf.getframerate()
        n_frames = wf.getnframes()
        raw = wf.readframes(n_frames)
    if sampwidth != 2:
        raise ValueError(f"Expected 16-bit PCM WAV in {path}, got {sampwidth * 8}-bit")
    total_samples = len(raw) // 2
    ints = struct.unpack(f"<{total_samples}h", raw)
    if channels > 1:
        ints = ints[::channels]
    return [s / 32768.0 for s in ints], sample_rate


def write_wav_mono_f32(path: Path, samples: list[float], sample_rate: int = 16_000) -> None:
    """Write mono float32 samples in `[-1.0, 1.0]` to a 16-bit PCM WAV file."""
    path.parent.mkdir(parents=True, exist_ok=True)
    pcm = [max(-32768, min(32767, int(s * 32767.0))) for s in samples]
    raw = struct.pack(f"<{len(pcm)}h", *pcm)
    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        wf.writeframes(raw)


def record_clip(path: Path, *, duration_s: float = 2.0, sample_rate: int = 16_000) -> Path:
    """Record `duration_s` seconds from the default microphone into `path`."""
    target_samples = int(duration_s * sample_rate)
    collected: list[float] = []
    with SoundDeviceInput(sample_rate=sample_rate, frame_ms=80) as mic:
        while len(collected) < target_samples:
            frame = mic.read(timeout=0.5)
            if frame is not None:
                collected.extend(frame)
    write_wav_mono_f32(path, collected[:target_samples], sample_rate=sample_rate)
    return path


def _score_clip(
    detector: WakeWordDetector,
    samples: list[float],
    *,
    frame_samples: int = 1280,
    threshold: float = 0.5,
) -> tuple[float, int]:
    detector.reset()
    max_score = 0.0
    triggers = 0
    in_trigger = False
    for idx in range(0, len(samples), frame_samples):
        chunk = samples[idx : idx + frame_samples]
        if len(chunk) < frame_samples:
            chunk = chunk + [0.0] * (frame_samples - len(chunk))
        score = detector.score(chunk)
        max_score = max(max_score, score)
        if score >= threshold and not in_trigger:
            triggers += 1
            in_trigger = True
        elif score < threshold:
            in_trigger = False
    return max_score, triggers


def evaluate_wake_clips(
    positive_dir: Path,
    ambient_dir: Path,
    *,
    detector: WakeWordDetector | None = None,
    threshold: float = 0.15,
    frame_samples: int = 1280,
    enforce_thresholds: bool = False,
    report_path: Path | None = DEFAULT_REPORT_PATH,
) -> dict[str, Any]:
    """Compute wake-word miss rate and false-accepts/hour over `.wav` directories."""
    det = detector if detector is not None else OpenWakeWordDetector()
    pos_files = sorted(positive_dir.glob("*.wav")) if positive_dir.is_dir() else []
    amb_files = sorted(ambient_dir.glob("*.wav")) if ambient_dir.is_dir() else []

    misses = 0
    pos_scores: list[float] = []
    for wav in pos_files:
        samples, _sr = read_wav_mono_f32(wav)
        max_s, _ = _score_clip(det, samples, frame_samples=frame_samples, threshold=threshold)
        pos_scores.append(max_s)
        if max_s < threshold:
            misses += 1

    fa_count = 0
    total_ambient_s = 0.0
    for wav in amb_files:
        samples, sr = read_wav_mono_f32(wav)
        total_ambient_s += len(samples) / sr if sr > 0 else 0.0
        _max_s, triggers = _score_clip(
            det, samples, frame_samples=frame_samples, threshold=threshold
        )
        fa_count += triggers

    miss_rate = misses / len(pos_files) if pos_files else 0.0
    fa_per_hour = (fa_count / (total_ambient_s / 3600.0)) if total_ambient_s > 0 else 0.0
    report = {
        "suite": "voice_wake",
        "positive_clips": len(pos_files),
        "misses": misses,
        "miss_rate": miss_rate,
        "ambient_clips": len(amb_files),
        "ambient_seconds": round(total_ambient_s, 2),
        "false_accepts": fa_count,
        "fa_per_hour": round(fa_per_hour, 3),
        "threshold": threshold,
    }

    if report_path is not None:
        report_path.parent.mkdir(parents=True, exist_ok=True)
        report_path.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")

    if enforce_thresholds:
        if not pos_files or not amb_files:
            raise AssertionError("Both positive and ambient .wav clips are required")
        if miss_rate >= 0.10:
            raise AssertionError(f"Wake miss_rate {miss_rate:.1%} >= 10%")
        if fa_per_hour >= 1.0:
            raise AssertionError(f"Wake fa_per_hour {fa_per_hour:.2f} >= 1.0")
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Record or evaluate wake-word clips (P4-09).")
    parser.add_argument("--audio-dir", type=Path, default=DEFAULT_AUDIO_DIR)
    parser.add_argument("--threshold", type=float, default=0.15)
    parser.add_argument("--record-positive", type=int, default=0, help="Record N 2s wake clips")
    parser.add_argument("--record-ambient", type=float, default=0.0, help="Record S ambient secs")
    args = parser.parse_args()

    pos_dir = args.audio_dir / "positive"
    amb_dir = args.audio_dir / "ambient"

    for i in range(args.record_positive):
        input(f"[{i + 1}/{args.record_positive}] Press Enter and say 'Pixel'...")
        out = pos_dir / f"wake_{i + 1:03d}.wav"
        record_clip(out, duration_s=2.0)
        print(f"Saved {out}")

    if args.record_ambient > 0:
        out = amb_dir / "ambient_001.wav"
        print(f"Recording {args.record_ambient}s of ambient audio...")
        record_clip(out, duration_s=args.record_ambient)
        print(f"Saved {out}")

    if args.record_positive == 0 and args.record_ambient == 0:
        rep = evaluate_wake_clips(
            pos_dir,
            amb_dir,
            threshold=args.threshold,
            enforce_thresholds=True,
        )
        print(
            f"voice_wake: miss={rep['misses']}/{rep['positive_clips']} "
            f"({rep['miss_rate']:.1%}), fa/hr={rep['fa_per_hour']}"
        )
