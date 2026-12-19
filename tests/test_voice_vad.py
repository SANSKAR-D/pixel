"""Tests for SileroVad wrapper, EnergyVad, and Endpointer (P4-02)."""

from __future__ import annotations

import unittest

from pixel.voice import Endpointer, EnergyVad, SileroVad, VadDetector


class _DummyTorchScalar:
    def __init__(self, value: float) -> None:
        self._value = value

    def item(self) -> float:
        return self._value


class _FakeSileroModel:
    def __init__(self) -> None:
        self.reset_called = False

    def __call__(self, tensor: object, sr: int) -> _DummyTorchScalar:
        del tensor, sr
        return _DummyTorchScalar(0.9)

    def reset_states(self) -> None:
        self.reset_called = True


class VoiceVadTests(unittest.TestCase):
    def test_energy_vad_and_endpointer_utterance_lifecycle(self) -> None:
        vad = EnergyVad(threshold_rms=0.05)
        self.assertIsInstance(vad, VadDetector)
        ep = Endpointer(
            vad,
            sample_rate=1000,
            threshold=0.5,
            min_speech_ms=100,
            silence_ms=150,
            max_utterance_ms=1000,
        )
        # 50ms frames at 1000 Hz = 50 samples.
        silence = [0.0] * 50
        speech = [0.2] * 50

        # Brief 50ms noise blip does not trigger speech_start.
        self.assertEqual(ep.process_frame(speech), [])
        self.assertEqual(ep.process_frame(silence), [])
        self.assertFalse(ep.is_speaking)

        # Two consecutive 50ms speech frames (100ms) trigger speech_start.
        self.assertEqual(ep.process_frame(speech), [])
        started = ep.process_frame(speech)
        self.assertEqual([e.type for e in started], ["speech_start"])
        self.assertTrue(ep.is_speaking)

        # One more speech frame emits speech_chunk.
        chunks = ep.process_frame(speech)
        self.assertEqual([e.type for e in chunks], ["speech_chunk"])

        # Three consecutive 50ms silence frames (150ms) emit speech_end.
        ep.process_frame(silence)
        ep.process_frame(silence)
        ended = ep.process_frame(silence)
        self.assertEqual([e.type for e in ended], ["speech_chunk", "speech_end"])
        self.assertFalse(ep.is_speaking)
        self.assertEqual(len(ended[-1].audio), 300)

    def test_endpointer_cuts_off_at_max_utterance_ms(self) -> None:
        ep = Endpointer(
            EnergyVad(threshold_rms=0.05),
            sample_rate=1000,
            min_speech_ms=50,
            silence_ms=500,
            max_utterance_ms=150,
        )
        speech = [0.2] * 50
        self.assertEqual([e.type for e in ep.process_frame(speech)], ["speech_start"])
        self.assertEqual([e.type for e in ep.process_frame(speech)], ["speech_chunk"])
        final = ep.process_frame(speech)
        self.assertEqual([e.type for e in final], ["speech_chunk", "speech_end"])

    def test_silero_vad_reset_delegates_to_model(self) -> None:
        fake = _FakeSileroModel()
        vad = SileroVad(model=fake)
        vad.reset()
        self.assertTrue(fake.reset_called)


if __name__ == "__main__":
    unittest.main()
