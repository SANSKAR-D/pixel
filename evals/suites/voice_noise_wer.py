"""WER in noise (with ANC) vs quiet evaluation suite (P5-09, Gate 5)."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any

import numpy as np

from evals.suites.voice_wake import read_wav_mono_f32
from evals.suites.voice_wer import (
    DEFAULT_AUDIO_DIR,
    load_wer_phrases,
    resample_audio,
    word_error_rate,
)
from pixel.voice import (
    FasterWhisperSTT,
    KokoroTTS,
    NoiseSuppressor,
    SpectralNoiseSuppressor,
    SpeechToText,
    TextToSpeech,
)

DEFAULT_REPORT_PATH = (
    Path(__file__).resolve().parents[1] / "reports" / "voice_noise_wer_latest.json"
)


def add_stationary_noise(
    samples: list[float],
    *,
    snr_db: float = 12.0,
    seed: int = 0,
) -> list[float]:
    """Mix stationary white noise into `samples` at target `snr_db`."""
    arr = np.asarray(samples, dtype=np.float32)
    if arr.size == 0:
        return []
    sig_rms = float(np.sqrt(np.mean(np.square(arr))))
    if sig_rms <= 1e-8:
        return arr.tolist()
    noise_rms = sig_rms / (10.0 ** (snr_db / 20.0))
    rng = np.random.default_rng(seed)
    noise = rng.normal(0.0, noise_rms, arr.size).astype(np.float32)
    return np.clip(arr + noise, -1.0, 1.0).tolist()


def _apply_anc(samples: list[float], anc: NoiseSuppressor, *, frame_len: int = 512) -> list[float]:
    anc.reset()
    out: list[float] = []
    # Prepend 0.25s of leading noise-floor warmup? No, process frames as captured.
    for start in range(0, len(samples), frame_len):
        out.extend(anc.suppress(samples[start : start + frame_len], sample_rate=16_000))
    return out


def run_noise_wer_eval(
    *,
    stt: SpeechToText | None = None,
    tts: TextToSpeech | None = None,
    anc_factory: type[SpectralNoiseSuppressor] = SpectralNoiseSuppressor,
    cases: list[dict[str, Any]] | None = None,
    audio_dir: Path | None = DEFAULT_AUDIO_DIR,
    snr_db: float = 12.0,
    max_delta: float = 0.05,
    enforce_thresholds: bool = False,
    report_path: Path | None = DEFAULT_REPORT_PATH,
) -> dict[str, Any]:
    """Compare STT WER in quiet vs noisy+ANC audio; enforce delta <= `max_delta`."""
    dataset = cases if cases is not None else load_wer_phrases()
    active_stt = stt if stt is not None else FasterWhisperSTT()
    active_tts = tts

    results: list[dict[str, Any]] = []
    for idx, case in enumerate(dataset):
        cid = str(case["id"])
        ref = str(case["text"])
        wav_path = audio_dir / f"{cid}.wav" if audio_dir is not None else None
        if wav_path is not None and wav_path.exists():
            audio_16k, sr = read_wav_mono_f32(wav_path)
            if sr != 16_000:
                audio_16k = resample_audio(audio_16k, sr, 16_000)
        else:
            if active_tts is None:
                active_tts = KokoroTTS()
            raw, sr = active_tts.synthesize(ref)
            audio_16k = resample_audio(raw, sr, 16_000)

        quiet_hyp = active_stt.transcribe(audio_16k, sample_rate=16_000)
        quiet_wer = word_error_rate(ref, quiet_hyp)

        # Pad 0.3s leading noise so ANC estimates noise floor before speech starts.
        sig_rms = float(np.sqrt(np.mean(np.square(np.asarray(audio_16k, dtype=np.float32)))))
        noise_rms = sig_rms / (10.0 ** (snr_db / 20.0)) if sig_rms > 1e-8 else 0.002
        lead = np.random.default_rng(1000 + idx).normal(0.0, noise_rms, 4800).tolist()
        noisy = add_stationary_noise(audio_16k, snr_db=snr_db, seed=idx)
        cleaned = _apply_anc(lead + noisy, anc_factory())[4800:]

        noise_hyp = active_stt.transcribe(cleaned, sample_rate=16_000)
        noise_wer = word_error_rate(ref, noise_hyp)

        results.append(
            {
                "id": cid,
                "quiet_wer": round(quiet_wer, 4),
                "noise_anc_wer": round(noise_wer, 4),
            }
        )

    avg_quiet = sum(r["quiet_wer"] for r in results) / max(1, len(results))
    avg_noise = sum(r["noise_anc_wer"] for r in results) / max(1, len(results))
    delta = avg_noise - avg_quiet

    summary: dict[str, Any] = {
        "total_phrases": len(results),
        "snr_db": snr_db,
        "quiet_wer": round(avg_quiet, 4),
        "noise_anc_wer": round(avg_noise, 4),
        "wer_delta": round(delta, 4),
        "max_delta": max_delta,
        "passed": delta <= max_delta,
        "results": results,
    }
    if report_path is not None:
        report_path.parent.mkdir(parents=True, exist_ok=True)
        report_path.write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")

    if enforce_thresholds and delta > max_delta:
        raise AssertionError(
            f"Noise WER delta {delta:.1%} exceeds {max_delta:.1%} "
            f"(quiet={avg_quiet:.1%}, noise+ANC={avg_noise:.1%})"
        )
    return summary


def main() -> None:
    parser = argparse.ArgumentParser(description="Run WER in noise vs quiet eval (P5-09)")
    parser.add_argument("--limit", type=int, default=10, help="Number of phrases to evaluate")
    parser.add_argument("--snr-db", type=float, default=12.0)
    parser.add_argument("--no-enforce", action="store_true")
    args = parser.parse_args()

    phrases = load_wer_phrases()[: args.limit] if args.limit else load_wer_phrases()
    rep = run_noise_wer_eval(
        cases=phrases,
        snr_db=args.snr_db,
        enforce_thresholds=not args.no_enforce,
    )
    print(
        f"voice_noise_wer: quiet={rep['quiet_wer']:.1%}, "
        f"noise+ANC={rep['noise_anc_wer']:.1%}, "
        f"delta={rep['wer_delta']:+.1%} ({rep['total_phrases']} phrases)"
    )


if __name__ == "__main__":
    main()
