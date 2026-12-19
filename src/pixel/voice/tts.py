"""TTS (Kokoro/Piper) with sentence streaming and `brief` spoken summary mode (P4-05)."""

from __future__ import annotations

import os
import re
from collections.abc import Iterator
from pathlib import Path
from typing import Any, Literal, Protocol, runtime_checkable

from pydantic import BaseModel

TtsMode = Literal["brief", "full", "mute"]

_CODE_BLOCK_RE = re.compile(r"```.*?```", re.DOTALL)
_INLINE_CODE_RE = re.compile(r"`([^`]+)`")
_MD_LINK_RE = re.compile(r"\[([^\]]+)\]\([^)]+\)")
_URL_RE = re.compile(r"https?://\S+")
_HEADING_OR_BULLET_RE = re.compile(r"^\s*(?:#{1,6}\s+|[-*+]\s+|\d+\.\s+)", re.MULTILINE)
_SENTENCE_SPLIT_RE = re.compile(r"(?<=[.!?])\s+")
_WHITESPACE_RE = re.compile(r"\s+")


class SpeechChunk(BaseModel):
    """One synthesized sentence of audio."""

    text: str
    samples: list[float]
    sample_rate: int = 24_000


@runtime_checkable
class TextToSpeech(Protocol):
    """Protocol for sentence-by-sentence local TTS synthesis."""

    def synthesize(self, text: str) -> tuple[list[float], int]: ...
    def stream(self, text: str) -> Iterator[SpeechChunk]: ...


def clean_for_speech(text: str) -> str:
    """Strip markdown, code blocks, and URLs so TTS never reads raw syntax aloud."""
    out = _CODE_BLOCK_RE.sub(" Code is on screen. ", text)
    out = _MD_LINK_RE.sub(r"\1", out)
    out = _URL_RE.sub("", out)
    out = _INLINE_CODE_RE.sub(r"\1", out)
    out = _HEADING_OR_BULLET_RE.sub("", out)
    out = out.replace("**", "").replace("__", "")
    return _WHITESPACE_RE.sub(" ", out).strip()


def split_sentences(text: str) -> list[str]:
    """Split cleaned text into non-empty sentences for streaming playback."""
    cleaned = clean_for_speech(text)
    if not cleaned:
        return []
    return [part.strip() for part in _SENTENCE_SPLIT_RE.split(cleaned) if part.strip()]


def to_spoken_summary(
    text: str,
    *,
    mode: TtsMode = "brief",
    max_sentences: int = 1,
    max_chars: int = 160,
) -> str:
    """Convert a full assistant reply into what TTS should actually speak."""
    if mode == "mute":
        return ""
    cleaned = clean_for_speech(text)
    if not cleaned:
        return ""
    if mode == "full":
        return cleaned

    sentences = split_sentences(cleaned)
    chosen: list[str] = []
    used = 0
    for sent in sentences[: max(1, max_sentences)]:
        if chosen and used + len(sent) + 1 > max_chars:
            break
        if not chosen and len(sent) > max_chars:
            chosen.append(sent[:max_chars].rsplit(" ", 1)[0].rstrip(",;:") + ".")
            break
        chosen.append(sent)
        used += len(sent) + (1 if len(chosen) > 1 else 0)

    spoken = " ".join(chosen).strip()
    if len(sentences) > len(chosen) or len(cleaned) > max_chars:
        if "on screen" not in spoken.lower():
            spoken = f"{spoken} The rest is on screen."
    return spoken


class _BaseLocalTTS:
    sample_rate: int = 24_000

    def synthesize(self, text: str) -> tuple[list[float], int]:
        raise NotImplementedError

    def stream(self, text: str, *, mode: TtsMode = "brief") -> Iterator[SpeechChunk]:
        """Yield synthesized `SpeechChunk`s sentence-by-sentence according to `mode`."""
        spoken = to_spoken_summary(text, mode=mode)
        for sentence in split_sentences(spoken):
            samples, sr = self.synthesize(sentence)
            yield SpeechChunk(text=sentence, samples=samples, sample_rate=sr)


class KokoroTTS(_BaseLocalTTS):
    """Lazy wrapper around Kokoro local TTS (or an injected `pipeline`)."""

    def __init__(
        self,
        *,
        voice: str = "af_heart",
        lang_code: str = "a",
        sample_rate: int = 24_000,
        pipeline: Any = None,
    ) -> None:
        self.voice = voice
        self.lang_code = lang_code
        self.sample_rate = sample_rate
        self._pipeline = pipeline

    def _ensure_loaded(self) -> None:
        if self._pipeline is not None:
            return
        try:
            os.environ.setdefault("HF_HUB_OFFLINE", "1")
            import torch

            if not hasattr(torch.jit, "script"):
                # torch>=2.16 removed torch.jit.script (imported by unused spacy plugin).
                torch.jit.script = lambda fn, *a, **kw: fn  # type: ignore[attr-defined]
            from kokoro import KPipeline
        except ImportError as exc:
            raise RuntimeError(
                "kokoro is not installed. Install with: uv pip install kokoro"
            ) from exc
        self._pipeline = KPipeline(lang_code=self.lang_code, repo_id="hexgrad/Kokoro-82M")

    def synthesize(self, text: str) -> tuple[list[float], int]:
        if not text.strip():
            return [], self.sample_rate
        self._ensure_loaded()
        chunks: list[float] = []
        for _gs, _ps, audio in self._pipeline(text, voice=self.voice):
            chunks.extend(float(x) for x in audio)
        return chunks, self.sample_rate


class PiperTTS(_BaseLocalTTS):
    """Lazy wrapper around Piper ONNX voice synthesis (or an injected `voice`)."""

    def __init__(
        self,
        model_path: str | Path = "models/tts/en_US-lessac-medium.onnx",
        *,
        sample_rate: int = 22_050,
        voice: Any = None,
    ) -> None:
        self.model_path = Path(model_path)
        self.sample_rate = sample_rate
        self._voice = voice

    def _ensure_loaded(self) -> None:
        if self._voice is not None:
            return
        try:
            from piper import PiperVoice
        except ImportError as exc:
            raise RuntimeError(
                "piper-tts is not installed. Install with: uv pip install piper-tts"
            ) from exc
        self._voice = PiperVoice.load(str(self.model_path))

    def synthesize(self, text: str) -> tuple[list[float], int]:
        if not text.strip():
            return [], self.sample_rate
        self._ensure_loaded()
        samples: list[float] = []
        for chunk in self._voice.synthesize(text):
            if hasattr(chunk, "audio_float_array"):
                samples.extend(float(x) for x in chunk.audio_float_array)
            else:
                samples.extend(float(x) for x in chunk)
        return samples, self.sample_rate
