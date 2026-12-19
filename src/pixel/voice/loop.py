"""Voice loop wiring: wake -> VAD -> STT -> orchestrator -> caption + TTS (P4-07)."""

from __future__ import annotations

import asyncio
import inspect
import threading
import time
from collections.abc import Awaitable, Callable, Sequence
from typing import Literal

from google.adk.agents import LlmAgent
from google.adk.runners import Runner
from google.adk.sessions import InMemorySessionService
from google.genai import types

from pixel.config import PixelConfig, load_config

from .audio import AudioInput
from .playback import PlaybackController
from .stt import SpeechToText
from .tts import TextToSpeech, TtsMode, split_sentences, to_spoken_summary
from .vad import Endpointer
from .wakeword import WakeWordListener

VoiceLoopState = Literal["IDLE_WAKE", "LISTENING", "THINKING", "SPEAKING"]
TextResponder = Callable[[str], Awaitable[str] | str]
CaptionCallback = Callable[[str, str], None]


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
        tts_mode: TtsMode = "brief",
        on_caption: CaptionCallback | None = None,
        on_wake: Callable[[], None] | None = None,
        listen_timeout_s: float = 10.0,
        require_wake_word: bool = True,
    ) -> None:
        self.wake_listener = wake_listener
        self.endpointer = endpointer
        self.stt = stt
        self.responder = responder
        self.tts = tts
        self.playback = playback
        self.tts_mode: TtsMode = tts_mode
        self.on_caption = on_caption
        self.on_wake = on_wake
        self.listen_timeout_s = listen_timeout_s
        self.require_wake_word = require_wake_word

        self.state: VoiceLoopState = "IDLE_WAKE" if require_wake_word else "LISTENING"
        self._listen_started_at = 0.0
        self._stop_event = threading.Event()

    def _call_responder(self, transcript: str) -> str:
        res = self.responder(transcript)
        if inspect.isawaitable(res):
            return str(asyncio.run(res))
        return str(res)

    def _handle_utterance(self, audio: Sequence[float]) -> str | None:
        transcript = self.stt.transcribe(audio).strip()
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
            if (
                self.require_wake_word
                and not self.endpointer.is_speaking
                and (ts - self._listen_started_at) > self.listen_timeout_s
            ):
                self.endpointer.reset()
                self.state = "IDLE_WAKE"
                return None

            for ev in self.endpointer.process_frame(samples):
                if ev.type == "speech_end":
                    return self._handle_utterance(ev.audio)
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
