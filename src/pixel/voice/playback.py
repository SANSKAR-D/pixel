"""Thread-safe TTS playback controller with queue, stop, and flush (P4-06)."""

from __future__ import annotations

import queue
import threading
from collections.abc import Sequence
from typing import TYPE_CHECKING

from .audio import AudioOutput
from .tts import SpeechChunk

if TYPE_CHECKING:
    from .aec import PlaybackReferenceBuffer


class PlaybackController:
    """Plays queued audio chunks sequentially and supports instant stop/flush for barge-in."""

    def __init__(
        self,
        output: AudioOutput,
        *,
        reference_buffer: PlaybackReferenceBuffer | None = None,
    ) -> None:
        self._output = output
        self._reference_buffer = reference_buffer
        self._queue: queue.Queue[tuple[list[float], int] | None] = queue.Queue()
        self._interrupt = threading.Event()
        self._stop_worker = threading.Event()
        self._playing = threading.Event()
        self._thread: threading.Thread | None = None

    @property
    def is_playing(self) -> bool:
        """Return True while a chunk is actively playing."""
        return self._playing.is_set()

    @property
    def pending_count(self) -> int:
        """Approximate number of queued chunks waiting to play."""
        return self._queue.qsize()

    def start(self) -> None:
        """Start the background playback worker thread."""
        if self._thread is not None and self._thread.is_alive():
            return
        self._stop_worker.clear()
        self._interrupt.clear()
        self._thread = threading.Thread(target=self._loop, daemon=True)
        self._thread.start()

    def enqueue(self, samples: Sequence[float], sample_rate: int = 24_000) -> None:
        """Add raw mono float32 samples to the playback queue."""
        if not samples:
            return
        self._interrupt.clear()
        self._queue.put((list(samples), sample_rate))

    def enqueue_chunk(self, chunk: SpeechChunk) -> None:
        """Add a synthesized `SpeechChunk` to the playback queue."""
        self.enqueue(chunk.samples, sample_rate=chunk.sample_rate)

    def stop(self) -> None:
        """Interrupt the currently playing chunk immediately."""
        self._interrupt.set()
        self._output.stop()
        if self._reference_buffer is not None:
            self._reference_buffer.clear()
        self._playing.clear()

    def flush(self) -> int:
        """Discard all pending queued chunks and return how many were dropped."""
        dropped = 0
        while True:
            try:
                item = self._queue.get_nowait()
            except queue.Empty:
                break
            if item is not None:
                dropped += 1
        return dropped

    def stop_and_flush(self) -> int:
        """Interrupt current playback and clear the queue (used on barge-in)."""
        dropped = self.flush()
        self.stop()
        return dropped

    def _loop(self) -> None:
        while not self._stop_worker.is_set():
            try:
                item = self._queue.get(timeout=0.1)
            except queue.Empty:
                continue
            if item is None:
                break
            samples, sample_rate = item
            self._interrupt.clear()
            self._playing.set()
            try:
                if self._reference_buffer is not None:
                    self._reference_buffer.push(samples, sample_rate=sample_rate)
                self._output.play(samples, sample_rate=sample_rate)
                duration_s = len(samples) / sample_rate if sample_rate > 0 else 0.0
                if duration_s > 0.0:
                    self._interrupt.wait(timeout=duration_s)
            finally:
                self._playing.clear()

    def close(self, timeout: float = 2.0) -> None:
        """Stop playback, flush remaining items, and join the worker thread."""
        self.stop_and_flush()
        self._stop_worker.set()
        self._queue.put(None)
        if self._thread is not None:
            self._thread.join(timeout=timeout)
            self._thread = None

    def __enter__(self) -> PlaybackController:
        self.start()
        return self

    def __exit__(self, *_: object) -> None:
        self.close()
