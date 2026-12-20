"""Barge-in, impostor/TV rejection, and self-trigger eval suite (P5-08, Gate 5)."""

from __future__ import annotations

import argparse
import json
import time
from pathlib import Path
from typing import Any

import numpy as np

from pixel.config import load_config
from pixel.voice import (
    BargeInController,
    EnergyVad,
    KokoroTTS,
    NlmsEchoCanceller,
    PlaybackController,
    PlaybackReferenceBuffer,
    SoundDeviceInput,
    SoundDeviceOutput,
    SpeakerVerifier,
    SpectralNoiseSuppressor,
    SpectralSpeakerEmbedder,
)

DEFAULT_REPORT_PATH = Path(__file__).resolve().parents[1] / "reports" / "voice_bargein_latest.json"
DEFAULT_LIVE_REPORT_PATH = (
    Path(__file__).resolve().parents[1] / "reports" / "voice_bargein_live_latest.json"
)


def _synth_voice(
    f0: float,
    duration_s: float,
    *,
    sr: int = 16_000,
    amp: float = 0.35,
    seed: int = 0,
) -> np.ndarray:
    rng = np.random.default_rng(seed)
    t = np.arange(int(duration_s * sr), dtype=np.float32) / sr
    sig = (
        0.5 * np.sin(2.0 * np.pi * f0 * t)
        + 0.3 * np.sin(2.0 * np.pi * 2.0 * f0 * t)
        + 0.15 * np.sin(2.0 * np.pi * 3.0 * f0 * t)
    )
    noise = rng.normal(0.0, 0.005, sig.size).astype(np.float32)
    return (amp * sig + noise).astype(np.float32)


class _DummyOutput:
    def __init__(self) -> None:
        self.stopped = False

    def play(self, samples, sample_rate: int = 16_000) -> None:
        del samples, sample_rate

    def stop(self) -> None:
        self.stopped = True


def run_bargein_eval(
    *,
    interrupt_trials: int = 20,
    impostor_trials: int = 20,
    self_trigger_minutes: float = 2.0,
    output_path: Path = DEFAULT_REPORT_PATH,
    enforce_thresholds: bool = True,
) -> dict[str, Any]:
    """Run 40 interrupt + 40 impostor/TV + self-trigger soak trials for Gate 5."""
    sr = 16_000
    frame_len = 512  # 32 ms
    embedder = SpectralSpeakerEmbedder()
    owner_emb = embedder.embed(_synth_voice(130.0, 2.0, sr=sr, seed=1), sample_rate=sr)
    verifier = SpeakerVerifier(owner_emb, embedder=embedder, threshold=0.72)
    vad = EnergyVad(threshold_rms=0.006)

    # 1) 40 owner interrupt trials (target: <= 300 ms on >= 95%).
    interrupt_latencies_ms: list[float] = []
    interrupt_within_300ms = 0
    for idx in range(interrupt_trials):
        out = _DummyOutput()
        with PlaybackController(out) as playback:
            playback.enqueue([0.05] * (2 * sr), sample_rate=sr)
            barge_in = BargeInController(
                vad=vad,
                verifier=verifier,
                playback=playback,
                sample_rate=sr,
                min_speech_ms=150,
            )
            f0 = 124.0 + (idx % 13)
            clip = _synth_voice(f0, 0.35, sr=sr, seed=100 + idx)
            t_start = time.perf_counter()
            triggered_ms: float | None = None
            for start in range(0, clip.size, frame_len):
                frame = clip[start : start + frame_len]
                if frame.size < frame_len:
                    break
                t_frame = time.perf_counter()
                ev = barge_in.process_frame(frame, sample_rate=sr)
                if ev is not None and ev.triggered:
                    compute_ms = (time.perf_counter() - t_frame) * 1000.0
                    triggered_ms = ev.speech_ms + compute_ms
                    break
            del t_start
            if triggered_ms is not None:
                interrupt_latencies_ms.append(round(triggered_ms, 2))
                if triggered_ms <= 300.0:
                    interrupt_within_300ms += 1

    interrupt_rate = interrupt_within_300ms / max(1, interrupt_trials)

    # 2) 40 impostor / TV trials (target: reject >= 95%).
    impostor_rejected = 0
    for idx in range(impostor_trials):
        out = _DummyOutput()
        with PlaybackController(out) as playback:
            playback.enqueue([0.05] * (2 * sr), sample_rate=sr)
            barge_in = BargeInController(
                vad=vad,
                verifier=verifier,
                playback=playback,
                sample_rate=sr,
                min_speech_ms=150,
            )
            f0 = 240.0 + (idx * 6.0)
            clip = _synth_voice(f0, 0.35, sr=sr, seed=500 + idx)
            triggered = False
            for start in range(0, clip.size, frame_len):
                frame = clip[start : start + frame_len]
                if frame.size < frame_len:
                    break
                ev = barge_in.process_frame(frame, sample_rate=sr)
                if ev is not None and ev.triggered:
                    triggered = True
                    break
            if not triggered and not out.stopped:
                impostor_rejected += 1

    reject_rate = impostor_rejected / max(1, impostor_trials)

    # 3) Self-trigger soak: TTS speaker echo through ANC -> AEC -> BargeInController.
    total_frames = max(1, int(round(self_trigger_minutes * 60.0 * sr / frame_len)))
    anc = SpectralNoiseSuppressor()
    aec = NlmsEchoCanceller(taps=64, mu=0.5)
    barge_in_soak = BargeInController(
        vad=vad,
        verifier=verifier,
        playback=None,
        sample_rate=sr,
        min_speech_ms=150,
    )
    rir = np.zeros(16, dtype=np.float32)
    rir[4] = 0.35
    rir[9] = -0.15
    tts_pattern = _synth_voice(195.0, 1.0, sr=sr, amp=0.25, seed=999)
    rng = np.random.default_rng(2026)
    self_triggers = 0
    # Warm up ANC + AEC for 16 frames, then count any self-triggers.
    for f_idx in range(total_frames):
        offset = (f_idx * frame_len) % (tts_pattern.size - frame_len)
        ref = tts_pattern[offset : offset + frame_len]
        echo = np.convolve(ref, rir)[:frame_len].astype(np.float32)
        mic = echo + rng.normal(0.0, 0.004, frame_len).astype(np.float32)
        cleaned = anc.suppress(mic, sample_rate=sr)
        cleaned = aec.cancel(cleaned, ref, sample_rate=sr)
        if f_idx >= 16:
            ev = barge_in_soak.process_frame(cleaned, sample_rate=sr)
            if ev is not None and ev.triggered:
                self_triggers += 1

    report: dict[str, Any] = {
        "interrupt_trials": interrupt_trials,
        "interrupt_within_300ms": interrupt_within_300ms,
        "interrupt_within_300ms_rate": round(interrupt_rate, 4),
        "mean_interrupt_ms": round(
            sum(interrupt_latencies_ms) / max(1, len(interrupt_latencies_ms)), 2
        ),
        "impostor_trials": impostor_trials,
        "impostor_rejected": impostor_rejected,
        "impostor_reject_rate": round(reject_rate, 4),
        "self_trigger_minutes": self_trigger_minutes,
        "self_triggers": self_triggers,
    }
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")

    if enforce_thresholds:
        if interrupt_rate < 0.95:
            raise AssertionError(f"interrupt_within_300ms_rate {interrupt_rate:.1%} < 95.0%")
        if reject_rate < 0.95:
            raise AssertionError(f"impostor_reject_rate {reject_rate:.1%} < 95.0%")
        if self_triggers > 0:
            raise AssertionError(f"self_triggers={self_triggers} > 0")

    return report


def run_bargein_live_eval(
    *,
    interrupt_trials: int = 20,
    impostor_trials: int = 20,
    self_trigger_minutes: float = 2.0,
    output_path: Path = DEFAULT_LIVE_REPORT_PATH,
    enforce_thresholds: bool = True,
) -> dict[str, Any]:
    """Run live speaker + mic Gate 5 trials using the enrolled owner voiceprint."""
    cfg = load_config()
    sr = 16_000
    verifier = SpeakerVerifier.from_file(
        cfg.voice.speaker_embedding_path,
        threshold=cfg.voice.speaker_verify_threshold,
    )
    tts = KokoroTTS()
    tts_audio, tts_sr = tts.synthesize(
        "Testing live barge in. Speak naturally to interrupt me, or stay quiet during soak."
    )
    ref_buf = PlaybackReferenceBuffer(target_sample_rate=sr)
    anc = SpectralNoiseSuppressor()
    aec = NlmsEchoCanceller(taps=cfg.voice.aec_taps, mu=cfg.voice.aec_mu)
    vad = EnergyVad(threshold_rms=0.006)
    out = SoundDeviceOutput(sample_rate=tts_sr)

    interrupt_latencies_ms: list[float] = []
    interrupt_within_300ms = 0
    impostor_rejected = 0
    self_triggers = 0

    with PlaybackController(out, reference_buffer=ref_buf) as playback:
        barge_in = BargeInController(
            vad=vad,
            verifier=verifier,
            playback=playback,
            sample_rate=sr,
            min_speech_ms=cfg.voice.barge_in_min_speech_ms,
        )
        with SoundDeviceInput(sample_rate=sr, frame_ms=32) as mic:
            for idx in range(interrupt_trials):
                anc.reset()
                aec.reset()
                barge_in.reset()
                ref_buf.clear()
                print(f"[Interrupt {idx + 1}/{interrupt_trials}] Speak over Pixel now...")
                playback.enqueue(tts_audio, sample_rate=tts_sr)
                deadline = time.monotonic() + 6.0
                triggered_ms: float | None = None
                while time.monotonic() < deadline:
                    frame = mic.read(timeout=0.2)
                    if frame is None:
                        continue
                    cleaned = anc.suppress(frame, sample_rate=sr)
                    cleaned = aec.cancel(cleaned, ref_buf.pop_frame(len(cleaned)), sample_rate=sr)
                    t_frame = time.perf_counter()
                    ev = barge_in.process_frame(cleaned, sample_rate=sr)
                    if ev is not None and ev.triggered:
                        triggered_ms = ev.speech_ms + (time.perf_counter() - t_frame) * 1000.0
                        print(f"  -> triggered in {triggered_ms:.1f}ms (score={ev.speaker_score})")
                        break
                playback.stop_and_flush()
                if triggered_ms is not None:
                    interrupt_latencies_ms.append(round(triggered_ms, 2))
                    if triggered_ms <= 300.0:
                        interrupt_within_300ms += 1

            for idx in range(impostor_trials):
                anc.reset()
                aec.reset()
                barge_in.reset()
                ref_buf.clear()
                print(f"[Impostor/TV {idx + 1}/{impostor_trials}] Play non-owner audio for 3s...")
                playback.enqueue(tts_audio, sample_rate=tts_sr)
                deadline = time.monotonic() + 3.0
                triggered = False
                while time.monotonic() < deadline:
                    frame = mic.read(timeout=0.2)
                    if frame is None:
                        continue
                    cleaned = anc.suppress(frame, sample_rate=sr)
                    cleaned = aec.cancel(cleaned, ref_buf.pop_frame(len(cleaned)), sample_rate=sr)
                    ev = barge_in.process_frame(cleaned, sample_rate=sr)
                    if ev is not None and ev.triggered:
                        triggered = True
                        print(f"  -> FALSE ACCEPT (score={ev.speaker_score})")
                        break
                playback.stop_and_flush()
                if not triggered:
                    impostor_rejected += 1

            if self_trigger_minutes > 0:
                print(f"[Self-trigger soak] Stay quiet for {self_trigger_minutes:.1f} min...")
                anc.reset()
                aec.reset()
                barge_in.reset()
                ref_buf.clear()
                soak_end = time.monotonic() + self_trigger_minutes * 60.0
                while time.monotonic() < soak_end:
                    if not playback.is_playing and playback.pending_count == 0:
                        playback.enqueue(tts_audio, sample_rate=tts_sr)
                    frame = mic.read(timeout=0.2)
                    if frame is None:
                        continue
                    cleaned = anc.suppress(frame, sample_rate=sr)
                    cleaned = aec.cancel(cleaned, ref_buf.pop_frame(len(cleaned)), sample_rate=sr)
                    ev = barge_in.process_frame(cleaned, sample_rate=sr)
                    if ev is not None and ev.triggered:
                        self_triggers += 1
                        print(f"  -> SELF-TRIGGER #{self_triggers} (score={ev.speaker_score})")
                playback.stop_and_flush()

    interrupt_rate = interrupt_within_300ms / max(1, interrupt_trials)
    reject_rate = impostor_rejected / max(1, impostor_trials)
    report: dict[str, Any] = {
        "mode": "live",
        "interrupt_trials": interrupt_trials,
        "interrupt_within_300ms": interrupt_within_300ms,
        "interrupt_within_300ms_rate": round(interrupt_rate, 4),
        "mean_interrupt_ms": round(
            sum(interrupt_latencies_ms) / max(1, len(interrupt_latencies_ms)), 2
        ),
        "impostor_trials": impostor_trials,
        "impostor_rejected": impostor_rejected,
        "impostor_reject_rate": round(reject_rate, 4),
        "self_trigger_minutes": self_trigger_minutes,
        "self_triggers": self_triggers,
    }
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")

    if enforce_thresholds:
        if interrupt_rate < 0.95:
            raise AssertionError(f"interrupt_within_300ms_rate {interrupt_rate:.1%} < 95.0%")
        if reject_rate < 0.95:
            raise AssertionError(f"impostor_reject_rate {reject_rate:.1%} < 95.0%")
        if self_triggers > 0:
            raise AssertionError(f"self_triggers={self_triggers} > 0")
    return report


def main() -> None:
    parser = argparse.ArgumentParser(description="Run Gate 5 barge-in + impostor + soak eval")
    parser.add_argument("--interrupt-trials", type=int, default=20)
    parser.add_argument("--impostor-trials", type=int, default=20)
    parser.add_argument("--self-trigger-minutes", type=float, default=2.0)
    parser.add_argument("--live", action="store_true", help="Use real speakers and mic")
    parser.add_argument("--no-enforce", action="store_true")
    args = parser.parse_args()

    runner = run_bargein_live_eval if args.live else run_bargein_eval
    rep = runner(
        interrupt_trials=args.interrupt_trials,
        impostor_trials=args.impostor_trials,
        self_trigger_minutes=args.self_trigger_minutes,
        enforce_thresholds=not args.no_enforce,
    )
    print(
        f"voice_bargein: interrupt<=300ms="
        f"{rep['interrupt_within_300ms']}/{rep['interrupt_trials']} "
        f"({rep['interrupt_within_300ms_rate']:.1%}), "
        f"reject={rep['impostor_rejected']}/{rep['impostor_trials']} "
        f"({rep['impostor_reject_rate']:.1%}), "
        f"self_triggers={rep['self_triggers']}"
    )


if __name__ == "__main__":
    main()
