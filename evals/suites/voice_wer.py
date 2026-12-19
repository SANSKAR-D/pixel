"""50-phrase Word Error Rate (WER) evaluation suite (P4-10)."""

from __future__ import annotations

import argparse
import json
import re
from pathlib import Path
from typing import Any

from evals.suites.voice_wake import read_wav_mono_f32
from pixel.voice import FasterWhisperSTT, KokoroTTS, SpeechToText, TextToSpeech

WER_PHRASES_PATH = Path(__file__).resolve().parents[1] / "datasets" / "wer_phrases.jsonl"
DEFAULT_AUDIO_DIR = Path(__file__).resolve().parents[1] / "audio" / "wer"
DEFAULT_REPORT_PATH = Path(__file__).resolve().parents[1] / "reports" / "voice_wer_latest.json"

_PUNCT_RE = re.compile(r"[^a-z0-9\s]+")


def load_wer_phrases(path: Path = WER_PHRASES_PATH) -> list[dict[str, Any]]:
    """Load the 50-phrase WER dataset from JSONL."""
    lines = path.read_text(encoding="utf-8").splitlines()
    return [json.loads(line) for line in lines if line.strip()]


def _normalize_words(text: str) -> list[str]:
    cleaned = _PUNCT_RE.sub(" ", text.lower())
    return [w for w in cleaned.split() if w]


def word_error_rate(reference: str, hypothesis: str) -> float:
    """Compute normalized word error rate `(S + D + I) / N`."""
    ref = _normalize_words(reference)
    hyp = _normalize_words(hypothesis)
    if not ref:
        return 0.0 if not hyp else 1.0

    dp = list(range(len(hyp) + 1))
    for i, r_word in enumerate(ref, start=1):
        prev = dp[0]
        dp[0] = i
        for j, h_word in enumerate(hyp, start=1):
            cur = dp[j]
            if r_word == h_word:
                dp[j] = prev
            else:
                dp[j] = 1 + min(prev, dp[j], dp[j - 1])
            prev = cur
    return dp[-1] / len(ref)


def resample_audio(samples: list[float], src_sr: int, dst_sr: int) -> list[float]:
    """Resample mono float32 audio from `src_sr` to `dst_sr` using linear interpolation."""
    if not samples or src_sr == dst_sr:
        return list(samples)
    import numpy as np

    n_out = max(1, int(round(len(samples) * dst_sr / src_sr)))
    x_old = np.linspace(0.0, 1.0, num=len(samples), endpoint=False)
    x_new = np.linspace(0.0, 1.0, num=n_out, endpoint=False)
    return np.interp(x_new, x_old, np.asarray(samples, dtype=np.float32)).astype(float).tolist()


def run_wer_eval(
    *,
    stt: SpeechToText | None = None,
    tts: TextToSpeech | None = None,
    cases: list[dict[str, Any]] | None = None,
    audio_dir: Path | None = DEFAULT_AUDIO_DIR,
    threshold: float = 0.10,
    enforce_thresholds: bool = False,
    report_path: Path | None = DEFAULT_REPORT_PATH,
) -> dict[str, Any]:
    """Evaluate STT WER across 50 phrases (using `.wav` clips if present, else TTS audio)."""
    dataset = cases if cases is not None else load_wer_phrases()
    active_stt = stt if stt is not None else FasterWhisperSTT()
    active_tts = tts

    results: list[dict[str, Any]] = []
    total_wer = 0.0
    for item in dataset:
        wav_path = (audio_dir / f"{item['id']}.wav") if audio_dir is not None else None
        if wav_path is not None and wav_path.is_file():
            samples, sr = read_wav_mono_f32(wav_path)
        else:
            if active_tts is None:
                active_tts = KokoroTTS()
            samples, sr = active_tts.synthesize(item["text"])

        audio_16k = resample_audio(samples, sr, 16_000)
        hyp = active_stt.transcribe(audio_16k, sample_rate=16_000)
        wer = word_error_rate(item["text"], hyp)
        total_wer += wer
        results.append(
            {
                "id": item["id"],
                "reference": item["text"],
                "hypothesis": hyp,
                "wer": round(wer, 4),
            }
        )

    avg_wer = total_wer / len(results) if results else 0.0
    report = {
        "suite": "voice_wer",
        "total": len(results),
        "avg_wer": round(avg_wer, 4),
        "results": results,
    }

    if report_path is not None:
        report_path.parent.mkdir(parents=True, exist_ok=True)
        report_path.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")

    if enforce_thresholds and avg_wer >= threshold:
        raise AssertionError(f"voice_wer {avg_wer:.1%} >= {threshold:.1%}")
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Run 50-phrase WER evaluation (P4-10).")
    parser.add_argument("--limit", type=int, default=0, help="Max phrases to evaluate (0=all 50)")
    args = parser.parse_args()
    all_cases = load_wer_phrases()
    subset = all_cases[: args.limit] if args.limit > 0 else all_cases
    summary = run_wer_eval(cases=subset, enforce_thresholds=True)
    print(f"voice_wer: avg_wer={summary['avg_wer']:.1%} ({summary['total']} phrases)")
