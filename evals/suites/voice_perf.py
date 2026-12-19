"""Voice pipeline latency (p50/p95) and VRAM measurement suite (P4-11)."""

from __future__ import annotations

import argparse
import json
import subprocess
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

from pixel.voice import (
    EnergyVad,
    FasterWhisperSTT,
    KokoroTTS,
    OpenWakeWordDetector,
    SpeechToText,
    TextToSpeech,
    VadDetector,
    WakeWordDetector,
)

DEFAULT_REPORT_PATH = Path(__file__).resolve().parents[1] / "reports" / "voice_perf_latest.json"


def percentile(values: list[float], p: float) -> float:
    """Compute linear-interpolated percentile `p` in `[0, 100]`."""
    if not values:
        return 0.0
    ordered = sorted(values)
    if len(ordered) == 1:
        return ordered[0]
    rank = (p / 100.0) * (len(ordered) - 1)
    lo = int(rank)
    hi = min(lo + 1, len(ordered) - 1)
    frac = rank - lo
    return ordered[lo] + frac * (ordered[hi] - ordered[lo])


def measure_vram_mb() -> float | None:
    """Return current GPU VRAM usage in MB via torch.cuda or nvidia-smi, else None."""
    try:
        import torch

        if torch.cuda.is_available():
            return round(torch.cuda.max_memory_allocated() / (1024 * 1024), 2)
    except Exception:
        pass

    try:
        proc = subprocess.run(
            ["nvidia-smi", "--query-gpu=memory.used", "--format=csv,noheader,nounits"],
            capture_output=True,
            text=True,
            timeout=3,
            check=False,
        )
        if proc.returncode == 0 and proc.stdout.strip():
            first = proc.stdout.strip().splitlines()[0].strip()
            return float(first)
    except Exception:
        pass
    return None


def run_voice_perf_eval(
    *,
    trials: int = 5,
    wake_detector: WakeWordDetector | None = None,
    vad: VadDetector | None = None,
    stt: SpeechToText | None = None,
    tts: TextToSpeech | None = None,
    responder: Callable[[str], str] | None = None,
    p50_threshold_s: float = 1.5,
    enforce_thresholds: bool = False,
    report_path: Path | None = DEFAULT_REPORT_PATH,
) -> dict[str, Any]:
    """Measure per-stage and end-to-end voice turn latency (p50/p95) and VRAM."""
    det = wake_detector if wake_detector is not None else OpenWakeWordDetector()
    vad_det = vad if vad is not None else EnergyVad()
    active_stt = stt if stt is not None else FasterWhisperSTT()
    active_tts = tts if tts is not None else KokoroTTS()
    reply_fn = responder if responder is not None else (lambda text: f"Done. {text}")

    # Generate one short sample utterance once (excluded from timed trials).
    seed_audio, seed_sr = active_tts.synthesize("Check git status.")
    if seed_sr != 16_000 and seed_audio:
        from evals.suites.voice_wer import resample_audio

        utterance_16k = resample_audio(seed_audio, seed_sr, 16_000)
    else:
        utterance_16k = seed_audio or [0.0] * 16_000
    wake_frame = utterance_16k[:1280] if len(utterance_16k) >= 1280 else [0.0] * 1280
    vad_frame = utterance_16k[:512] if len(utterance_16k) >= 512 else [0.0] * 512

    # Warm up models once before timing steady-state turn latency.
    det.score(wake_frame)
    vad_det.probability(vad_frame)
    active_stt.transcribe(utterance_16k, sample_rate=16_000)
    active_tts.synthesize("Ready.")

    e2e_latencies: list[float] = []
    wake_ms_list: list[float] = []
    vad_ms_list: list[float] = []
    stt_ms_list: list[float] = []
    tts_ms_list: list[float] = []

    for _ in range(max(1, trials)):
        t_start = time.perf_counter()

        t0 = time.perf_counter()
        det.score(wake_frame)
        wake_ms_list.append((time.perf_counter() - t0) * 1000.0)

        t0 = time.perf_counter()
        vad_det.probability(vad_frame)
        vad_ms_list.append((time.perf_counter() - t0) * 1000.0)

        t0 = time.perf_counter()
        transcript = active_stt.transcribe(utterance_16k, sample_rate=16_000)
        stt_ms_list.append((time.perf_counter() - t0) * 1000.0)

        reply = reply_fn(transcript or "Check git status.")

        t0 = time.perf_counter()
        active_tts.synthesize(reply)
        tts_ms_list.append((time.perf_counter() - t0) * 1000.0)

        e2e_latencies.append(time.perf_counter() - t_start)

    p50_s = round(percentile(e2e_latencies, 50.0), 4)
    p95_s = round(percentile(e2e_latencies, 95.0), 4)
    vram_mb = measure_vram_mb()

    report = {
        "suite": "voice_perf",
        "trials": len(e2e_latencies),
        "p50_s": p50_s,
        "p95_s": p95_s,
        "avg_wake_ms": round(sum(wake_ms_list) / len(wake_ms_list), 2),
        "avg_vad_ms": round(sum(vad_ms_list) / len(vad_ms_list), 2),
        "avg_stt_ms": round(sum(stt_ms_list) / len(stt_ms_list), 2),
        "avg_tts_ms": round(sum(tts_ms_list) / len(tts_ms_list), 2),
        "vram_mb": vram_mb,
    }

    if report_path is not None:
        report_path.parent.mkdir(parents=True, exist_ok=True)
        report_path.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")

    if enforce_thresholds and p50_s >= p50_threshold_s:
        raise AssertionError(f"voice_perf p50 {p50_s:.3f}s >= {p50_threshold_s:.3f}s")
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Measure voice pipeline latency and VRAM (P4-11).")
    parser.add_argument("--trials", type=int, default=3)
    args = parser.parse_args()
    rep = run_voice_perf_eval(trials=args.trials, enforce_thresholds=True)
    print(
        f"voice_perf: p50={rep['p50_s']}s, p95={rep['p95_s']}s, "
        f"stt={rep['avg_stt_ms']}ms, tts={rep['avg_tts_ms']}ms, vram_mb={rep['vram_mb']}"
    )
