# ADR-004: Echo Cancellation, ANC, and Barge-In Architecture

- **Status:** Accepted
- **Date:** 2026-12-20

## Context

Phase 5 requires Pixel to support hands-free **barge-in** while TTS is playing (`SPEAKING → LISTENING` in `≤ 300 ms` for ≥ 95% of trials), avoid self-triggering on its own speaker output, suppress background noise (ANC), and reject impostors / TV speech via speaker verification.

We benchmarked package availability and latency on the target Windows + Python 3.13 environment (`numpy 2.5.0`, `onnxruntime 1.30.0`, `torch 2.16.0`).

## Observed Findings

- **Native C++ audio wheels (`aec_audio_processing`, `pyrnnoise`):** Not installed and frequently lack prebuilt `win_amd64` wheels for Python 3.13.
- **Playback interrupt latency:** `PlaybackController.stop_and_flush()` measured **`0.053 ms`**, leaving ~299 ms of the 300 ms Gate 5 budget for VAD + speaker verification.
- **Pure-`numpy` NLMS AEC:** A 64-tap Normalized Least Mean Squares adaptive filter achieved **`104.6 dB` ERLE** on a simulated room impulse response in **`240.5 ms` CPU per 1.0 s** of 16 kHz audio (`~7.7 ms` per 32 ms frame), with zero C++ compiler dependencies.

## Decision

1. **ANC (`P5-02`):** Implement a `NoiseSuppressor` protocol with a pure-`numpy` spectral-gating / Wiener suppressor as the default (and optional `pyrnnoise` / DeepFilterNet adapter if installed).
2. **AEC (`P5-03`):** Implement an `EchoCanceller` protocol with a pure-`numpy` **NLMS adaptive filter + double-talk detector** driven by a TTS playback reference ring buffer (resampling 24 kHz Kokoro output to 16 kHz mic rate).
3. **Speaker Verification (`P5-04`, `P5-05`):** Implement `SpeakerEmbedder` supporting `onnxruntime` ECAPA-TDNN ONNX models (plus a deterministic `numpy` MFCC/spectral fallback for offline tests), tuned via ROC against enrolled `~/.pixel/speaker/owner.npy`.
4. **Barge-In State Machine (`P5-06`, `P5-07`):** Run `ANC → AEC → VAD → SpeakerVerify` on mic frames during `SPEAKING`; trigger `PlaybackController.stop_and_flush()` when owner speech persists for `> 150 ms`, then enter extended-hangover `LISTENING` (`~1.2 s` silence, `"done"`/`"go"` keyword, or max duration).

## Alternatives Considered

- **Requiring `aec-audio-processing` / WebRTC C++ bindings:** Brittle on Windows Python 3.13; keep behind the `EchoCanceller` protocol as an optional upgrade.
- **Hardware-only AEC / headsets:** Works when headphones are worn, but fails on laptop speakers without software AEC.

## Consequences

- Zero new native build dependencies are required for Phase 5; everything runs on `numpy` + `onnxruntime` already in `pyproject.toml`.
- If room echo tails exceed 64–256 taps on specific hardware, tap length / step-size `mu` can be tuned in `config/default.yaml` or swapped for a WebRTC AEC backend without changing `BargeInController`.

## Revisit When

Prebuilt Windows Python 3.13+ wheels for WebRTC AEC / DeepFilterNet become standard or real-room 30-minute self-trigger tests show NLMS echo cancellation is insufficient.

## P5-10 Gemini Live Comparison Note

- **Gemini Live (`gemini-2.5-flash-native-audio-preview-12-2025` via ADK `run_live`):** `first_byte=6515.09 ms`, `total=8714.23 ms`, `audio_bytes=80640`; requires internet access, Gemini Live API quota, and emits thinking text alongside audio.
- **Local cascaded (`FasterWhisperSTT` + `KokoroTTS`):** `p50=809.1 ms` (`evals/reports/voice_perf_latest.json`), 100% offline, zero audio API quota.
- **Conclusion:** Keep `voice.gemini_live_enabled: false` as the default in `config/default.yaml`.
