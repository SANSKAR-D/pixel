"""Tests for PlaybackController queue, stop, and flush (P4-06)."""

from __future__ import annotations

import threading
import time
import unittest
from collections.abc import Sequence

from pixel.voice import PlaybackController


class _FakeOutput:
    def __init__(self) -> None:
        self.played: list[tuple[list[float], int]] = []
        self.stop_count = 0
        self.started_event = threading.Event()

    def play(self, samples: Sequence[float], sample_rate: int = 24_000) -> None:
        self.played.append((list(samples), sample_rate))
        self.started_event.set()

    def stop(self) -> None:
        self.stop_count += 1


class VoicePlaybackTests(unittest.TestCase):
    def test_queue_plays_sequentially(self) -> None:
        out = _FakeOutput()
        with PlaybackController(out) as player:
            player.enqueue([0.1, 0.2], sample_rate=1000)
            player.enqueue([0.3, 0.4], sample_rate=1000)
            deadline = time.monotonic() + 1.0
            while len(out.played) < 2 and time.monotonic() < deadline:
                time.sleep(0.02)
        self.assertEqual(
            out.played,
            [([0.1, 0.2], 1000), ([0.3, 0.4], 1000)],
        )

    def test_stop_and_flush_interrupts_and_drops_pending(self) -> None:
        out = _FakeOutput()
        with PlaybackController(out) as player:
            # 10s chunk so worker blocks in wait() until stop() interrupts it.
            player.enqueue([0.1] * 10_000, sample_rate=1000)
            self.assertTrue(out.started_event.wait(timeout=1.0))
            player.enqueue([0.2] * 10, sample_rate=1000)
            player.enqueue([0.3] * 10, sample_rate=1000)

            dropped = player.stop_and_flush()
            self.assertEqual(dropped, 2)
            self.assertGreaterEqual(out.stop_count, 1)
            self.assertEqual(player.pending_count, 0)
            self.assertFalse(player.is_playing)


if __name__ == "__main__":
    unittest.main()
