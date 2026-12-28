"""Voice loop wiring: wake -> VAD -> STT -> orchestrator -> caption + TTS (P4-07)."""

from __future__ import annotations

import asyncio
import inspect
import re
import threading
import time
from collections.abc import Awaitable, Callable, Sequence
from typing import Literal

from google.adk.agents import LlmAgent
from google.adk.runners import Runner
from google.adk.sessions import InMemorySessionService
from google.genai import types

from pixel.config import PixelConfig, load_config

from .aec import EchoCanceller, PlaybackReferenceBuffer
from .anc import NoiseSuppressor
from .audio import AudioInput
from .bargein import BargeInController, BargeInEvent
from .playback import PlaybackController
from .stt import SpeechToText
from .tts import TextToSpeech, TtsMode, split_sentences, to_spoken_summary
from .vad import Endpointer
from .wakeword import WakeWordListener

VoiceLoopState = Literal["IDLE_WAKE", "LISTENING", "THINKING", "SPEAKING"]
TextResponder = Callable[[str], Awaitable[str] | str]
CaptionCallback = Callable[[str, str], None]


def strip_stop_keyword(transcript: str, stop_keywords: Sequence[str]) -> tuple[str, bool]:
    """Strip a trailing stop keyword (e.g. 'done', 'go') and return `(cleaned, matched)`."""
    text = transcript.strip()
    if not text or not stop_keywords:
        return text, False
    escaped = "|".join(re.escape(k.strip()) for k in stop_keywords if k.strip())
    if not escaped:
        return text, False
    pattern = rf"(?:^|\s+)(?:{escaped})[\s.!?,]*$"
    match = re.search(pattern, text, flags=re.IGNORECASE)
    if not match:
        return text, False
    cleaned = text[: match.start()].strip(" ,.;:-")
    return cleaned, True


def create_orchestrator_responder(
    agent: LlmAgent | None = None,
    *,
    config: PixelConfig | None = None,
    session_id: str = "voice-session",
) -> Callable[[str], Awaitable[str]]:
    """Return an async `transcript -> reply_text` function backed by ADK `Runner`."""
    cfg = config if config is not None else load_config()
    if agent is None:
        from pixel.agents.agent import root_agent

        target_agent = root_agent
    else:
        target_agent = agent

    runner = Runner(
        app_name=cfg.app.name,
        agent=target_agent,
        session_service=InMemorySessionService(),
        auto_create_session=True,
    )

    async def _respond(transcript: str) -> str:
        msg = types.Content(role="user", parts=[types.Part(text=transcript)])
        final_text = ""
        async for event in runner.run_async(
            user_id="voice-user",
            session_id=session_id,
            new_message=msg,
        ):
            if event.content and event.content.parts:
                for part in event.content.parts:
                    if part.text:
                        final_text = part.text
        return final_text.strip()

    return _respond


class VoiceLoop:
    """Cascaded local voice loop: wake word -> VAD -> STT -> orchestrator -> TTS."""

    def __init__(
        self,
        *,
        wake_listener: WakeWordListener | None,
        endpointer: Endpointer,
        stt: SpeechToText,
        responder: TextResponder,
        tts: TextToSpeech | None = None,
        playback: PlaybackController | None = None,
        anc: NoiseSuppressor | None = None,
        aec: EchoCanceller | None = None,
        aec_reference: PlaybackReferenceBuffer | None = None,
        barge_in: BargeInController | None = None,
        sample_rate: int = 16_000,
        tts_mode: TtsMode = "brief",
        on_caption: CaptionCallback | None = None,
        on_wake: Callable[[], None] | None = None,
        on_barge_in: Callable[[BargeInEvent], None] | None = None,
        listen_timeout_s: float = 10.0,
        require_wake_word: bool = True,
        stop_keywords: Sequence[str] = ("done",),
        keyword_check_silence_ms: float = 500.0,
    ) -> None:
        self.wake_listener = wake_listener
        self.endpointer = endpointer
        self.stt = stt
        self.responder = responder
        self.tts = tts
        self.playback = playback
        self.anc = anc
        self.aec = aec
        self.aec_reference = aec_reference
        self.barge_in = barge_in
        self.sample_rate = sample_rate
        self.tts_mode: TtsMode = tts_mode
        self.on_caption = on_caption
        self.on_wake = on_wake
        self.on_barge_in = on_barge_in
        self.listen_timeout_s = listen_timeout_s
        self.require_wake_word = require_wake_word
        self.stop_keywords = tuple(k.strip().lower() for k in stop_keywords if k.strip())
        self.keyword_check_silence_ms = keyword_check_silence_ms

        self.state: VoiceLoopState = "IDLE_WAKE" if require_wake_word else "LISTENING"
        self._listen_started_at = 0.0
        self._keyword_checked_for_pause = False
        self._stop_event = threading.Event()

    def _call_responder(self, transcript: str) -> str:
        res = self.responder(transcript)
        if inspect.isawaitable(res):
            return str(asyncio.run(res))
        return str(res)

    def _handle_utterance(self, audio: Sequence[float]) -> str | None:
        raw_transcript = self.stt.transcribe(audio).strip()
        transcript, _ = strip_stop_keyword(raw_transcript, self.stop_keywords)
        if not transcript:
            self.state = "IDLE_WAKE" if self.require_wake_word else "LISTENING"
            return None

        self.state = "THINKING"
        reply = self._call_responder(transcript)
        if self.on_caption is not None:
            self.on_caption(transcript, reply)

        if self.tts is not None and self.playback is not None and self.tts_mode != "mute":
            self.state = "SPEAKING"
            spoken = to_spoken_summary(reply, mode=self.tts_mode)
            for sentence in split_sentences(spoken):
                samples, sr = self.tts.synthesize(sentence)
                self.playback.enqueue(samples, sample_rate=sr)
            if self.barge_in is not None and spoken.strip():
                self.barge_in.reset()
                return reply

        self.state = "IDLE_WAKE" if self.require_wake_word else "LISTENING"
        return reply

    def process_frame(
        self,
        samples: Sequence[float],
        *,
        now: float | None = None,
    ) -> str | None:
        """Process one audio frame; return the assistant's reply if an utterance finished."""
        ts = time.monotonic() if now is None else now
        if self.anc is not None:
            samples = self.anc.suppress(samples, sample_rate=self.sample_rate)
        if self.aec is not None:
            ref = (
                self.aec_reference.pop_frame(len(samples))
                if self.aec_reference is not None
                else None
            )
            samples = self.aec.cancel(samples, ref, sample_rate=self.sample_rate)

        if self.state == "IDLE_WAKE":
            if self.wake_listener is None:
                self.state = "LISTENING"
                self._listen_started_at = ts
                return None
            wake = self.wake_listener.process_frame(samples, now=ts)
            if wake is not None:
                self.endpointer.reset()
                self.state = "LISTENING"
                self._listen_started_at = ts
                if self.on_wake is not None:
                    self.on_wake()
            return None

        if self.state == "LISTENING":
            elapsed_listen = ts - self._listen_started_at
            if self.require_wake_word and (
                (not self.endpointer.is_speaking and elapsed_listen > self.listen_timeout_s)
                or elapsed_listen > max(self.listen_timeout_s * 3, 30.0)
            ):
                self.endpointer.reset()
                self.state = "IDLE_WAKE"
                return None

            for ev in self.endpointer.process_frame(samples):
                if ev.type == "speech_end":
                    self._keyword_checked_for_pause = False
                    return self._handle_utterance(ev.audio)

            if self.endpointer.is_speaking and self.stop_keywords:
                if self.endpointer.silence_ms_elapsed == 0.0:
                    self._keyword_checked_for_pause = False
                elif (
                    not self._keyword_checked_for_pause
                    and self.endpointer.silence_ms_elapsed >= self.keyword_check_silence_ms
                ):
                    self._keyword_checked_for_pause = True
                    tail = self.endpointer.utterance_tail(int(1.5 * self.sample_rate))
                    if tail:
                        tail_text = self.stt.transcribe(tail, sample_rate=self.sample_rate)
                        _, matched = strip_stop_keyword(tail_text, self.stop_keywords)
                        if matched:
                            done_ev = self.endpointer.finalize()
                            self._keyword_checked_for_pause = False
                            if done_ev is not None:
                                return self._handle_utterance(done_ev.audio)
        elif self.state == "SPEAKING":
            if self.barge_in is not None:
                barge = self.barge_in.process_frame(samples, sample_rate=self.sample_rate)
                if barge is not None and barge.triggered:
                    self.endpointer.reset()
                    # Seed endpointer with the owner's interrupt speech so first words aren't lost.
                    frame_len = max(1, len(samples))
                    for i in range(0, len(barge.buffered_audio), frame_len):
                        self.endpointer.process_frame(barge.buffered_audio[i : i + frame_len])
                    self.state = "LISTENING"
                    self._listen_started_at = ts
                    if self.on_barge_in is not None:
                        self.on_barge_in(barge)
                    return None
            if self.playback is None or (
                not self.playback.is_playing and self.playback.pending_count == 0
            ):
                self.state = "IDLE_WAKE" if self.require_wake_word else "LISTENING"
        return None

    def run(self, mic: AudioInput, *, read_timeout: float = 0.2) -> None:
        """Blocking loop reading frames from `mic` until `stop()` is called."""
        self._stop_event.clear()
        if self.playback is not None:
            self.playback.start()
        with mic:
            while not self._stop_event.is_set():
                frame = mic.read(timeout=read_timeout)
                if frame is not None:
                    self.process_frame(frame)

    def stop(self) -> None:
        """Signal `run()` to exit cleanly."""
        self._stop_event.set()
