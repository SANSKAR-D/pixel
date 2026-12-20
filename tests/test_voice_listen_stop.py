"""Tests for 'listen until I stop': hangover + 'done' keyword + max duration (P5-07)."""

from __future__ import annotations

from pixel.config import load_config
from pixel.voice import (
    Endpointer,
    EnergyVad,
    TranscriptSegment,
    VoiceLoop,
    strip_stop_keyword,
)


class _ScriptedSTT:
    def __init__(self, text: str) -> None:
        self.text = text
        self.calls = 0

    def transcribe(self, samples, *, sample_rate: int = 16_000) -> str:
        del samples, sample_rate
        self.calls += 1
        return self.text

    def stream(self, samples, *, sample_rate: int = 16_000):
        del samples, sample_rate
        yield TranscriptSegment(text=self.text, start_s=0.0, end_s=0.1)


def test_strip_stop_keyword_handles_punctuation_and_case() -> None:
    assert strip_stop_keyword("check my calendar done.", ("done", "go")) == (
        "check my calendar",
        True,
    )
    assert strip_stop_keyword("open notes, go!", ("done", "go")) == ("open notes", True)
    assert strip_stop_keyword("hello world", ("done", "go")) == ("hello world", False)


def test_hangover_survives_mid_sentence_pause_and_ends_after_full_silence() -> None:
    seen: list[str] = []
    loop = VoiceLoop(
        wake_listener=None,
        endpointer=Endpointer(
            EnergyVad(threshold_rms=0.02),
            sample_rate=16_000,
            min_speech_ms=64,
            silence_ms=1200,
        ),
        stt=_ScriptedSTT("first part second part"),
        responder=lambda text: seen.append(text) or "ok",
        require_wake_word=False,
        stop_keywords=("done", "go"),
    )
    speech = [0.2] * 512  # 32 ms
    silence = [0.0] * 512  # 32 ms

    # Start speaking (3 frames = 96 ms), then pause 640 ms (20 frames < 1200 ms).
    for _ in range(3):
        assert loop.process_frame(speech) is None
    for _ in range(20):
        assert loop.process_frame(silence) is None
    assert loop.endpointer.is_speaking is True
    assert seen == []

    # Resume speaking, then stay silent for >= 1200 ms (38 frames = 1216 ms).
    for _ in range(3):
        assert loop.process_frame(speech) is None
    reply = None
    for _ in range(38):
        reply = loop.process_frame(silence)
        if reply is not None:
            break
    assert reply == "ok"
    assert seen == ["first part second part"]


def test_done_keyword_finalizes_early_and_strips_keyword() -> None:
    seen: list[str] = []
    loop = VoiceLoop(
        wake_listener=None,
        endpointer=Endpointer(
            EnergyVad(threshold_rms=0.02),
            sample_rate=16_000,
            min_speech_ms=64,
            silence_ms=1200,
        ),
        stt=_ScriptedSTT("summarize my notes done"),
        responder=lambda text: seen.append(text) or "summarized",
        require_wake_word=False,
        stop_keywords=("done", "go"),
        keyword_check_silence_ms=350.0,
    )
    speech = [0.2] * 512
    silence = [0.0] * 512

    for _ in range(4):
        loop.process_frame(speech)

    # 11 silence frames = 352 ms -> triggers keyword check and ends before 1200 ms hangover!
    reply = None
    for _ in range(12):
        reply = loop.process_frame(silence)
        if reply is not None:
            break
    assert reply == "summarized"
    assert seen == ["summarize my notes"]


def test_max_utterance_duration_forces_speech_end() -> None:
    seen: list[str] = []
    loop = VoiceLoop(
        wake_listener=None,
        endpointer=Endpointer(
            EnergyVad(threshold_rms=0.02),
            sample_rate=16_000,
            min_speech_ms=64,
            silence_ms=1200,
            max_utterance_ms=320,
        ),
        stt=_ScriptedSTT("continuous speech"),
        responder=lambda text: seen.append(text) or "capped",
        require_wake_word=False,
    )
    speech = [0.2] * 512  # 32 ms per frame -> 10 frames = 320 ms
    reply = None
    for _ in range(12):
        reply = loop.process_frame(speech)
        if reply is not None:
            break
    assert reply == "capped"
    assert seen == ["continuous speech"]


def test_listen_until_stop_config_defaults() -> None:
    cfg = load_config()
    assert cfg.voice.hangover_ms == 1200
    assert cfg.voice.stop_keywords == ["done"]
    assert cfg.voice.max_utterance_ms == 30_000
