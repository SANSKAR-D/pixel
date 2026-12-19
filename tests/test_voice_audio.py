"""Tests for pixel.voice.audio abstraction and device selection (P4-01)."""

from __future__ import annotations

import unittest
from typing import Any

from pixel.voice import (
    AudioInput,
    AudioOutput,
    SoundDeviceInput,
    SoundDeviceOutput,
    list_audio_devices,
    select_audio_device,
)


class _FakeStream:
    def __init__(self, **kwargs: Any) -> None:
        self.kwargs = kwargs
        self.started = False
        self.closed = False

    def start(self) -> None:
        self.started = True

    def stop(self) -> None:
        self.started = False

    def close(self) -> None:
        self.closed = True


class _FakeSoundDevice:
    def __init__(self) -> None:
        self.played: list[tuple[list[float], float, int | None]] = []
        self.stopped = False
        self.last_stream: _FakeStream | None = None

    def query_devices(self) -> list[dict[str, Any]]:
        return [
            {
                "name": "Built-in Mic",
                "max_input_channels": 2,
                "max_output_channels": 0,
                "default_samplerate": 16000.0,
            },
            {
                "name": "Studio Speakers",
                "max_input_channels": 0,
                "max_output_channels": 2,
                "default_samplerate": 48000.0,
            },
        ]

    def InputStream(self, **kwargs: Any) -> _FakeStream:  # noqa: N802
        self.last_stream = _FakeStream(**kwargs)
        return self.last_stream

    def play(self, samples: list[float], samplerate: int, device: int | None = None) -> None:
        self.played.append((samples, samplerate, device))

    def stop(self) -> None:
        self.stopped = True


class VoiceAudioTests(unittest.TestCase):
    def test_list_and_select_devices(self) -> None:
        sd = _FakeSoundDevice()
        devices = list_audio_devices(sd_module=sd)
        self.assertEqual(len(devices), 2)

        self.assertIsNone(select_audio_device(None, kind="input", sd_module=sd))
        self.assertEqual(select_audio_device(0, kind="input", sd_module=sd).name, "Built-in Mic")  # type: ignore[union-attr]
        self.assertEqual(
            select_audio_device("speakers", kind="output", sd_module=sd).index,  # type: ignore[union-attr]
            1,
        )
        with self.assertRaises(ValueError):
            select_audio_device(1, kind="input", sd_module=sd)
        with self.assertRaises(ValueError):
            select_audio_device("missing", kind="output", sd_module=sd)

    def test_input_and_output_streams(self) -> None:
        sd = _FakeSoundDevice()
        inp = SoundDeviceInput(sample_rate=16_000, frame_ms=32, device="mic", sd_module=sd)
        out = SoundDeviceOutput(sample_rate=16_000, device="speakers", sd_module=sd)
        self.assertIsInstance(inp, AudioInput)
        self.assertIsInstance(out, AudioOutput)

        with inp:
            assert sd.last_stream is not None
            self.assertTrue(sd.last_stream.started)
            self.assertEqual(sd.last_stream.kwargs["device"], 0)
            callback = sd.last_stream.kwargs["callback"]
            callback([[0.1], [0.2]], 2, None, None)
            self.assertEqual(inp.read(timeout=0.1), [0.1, 0.2])
            self.assertIsNone(inp.read(timeout=0.01))
        assert sd.last_stream is not None
        self.assertTrue(sd.last_stream.closed)

        out.play([0.0, 0.5], sample_rate=16_000)
        self.assertEqual(sd.played, [([0.0, 0.5], 16_000, 1)])
        out.stop()
        self.assertTrue(sd.stopped)


if __name__ == "__main__":
    unittest.main()
