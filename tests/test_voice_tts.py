"""Tests for Kokoro/Piper TTS, sentence streaming, and brief spoken summary (P4-05)."""

from __future__ import annotations

import unittest

from pixel.voice import KokoroTTS, PiperTTS, TextToSpeech, split_sentences, to_spoken_summary


class _FakeKokoroPipeline:
    def __call__(self, text: str, voice: str = "af_heart") -> list[tuple[str, str, list[float]]]:
        del text, voice
        return [("", "", [0.1, 0.2])]


class _FakePiperVoice:
    def synthesize(self, text: str) -> list[list[float]]:
        del text
        return [[0.3, 0.4]]


class VoiceTtsTests(unittest.TestCase):
    def test_brief_full_and_mute_modes(self) -> None:
        reply = (
            "# Summary\n\n"
            "Updated `workspace.py` successfully. "
            "Here is the code:\n```python\nprint('hi')\n```\n"
            "See https://example.com for details. All tests passed!"
        )
        self.assertEqual(to_spoken_summary(reply, mode="mute"), "")
        brief = to_spoken_summary(reply, mode="brief")
        self.assertIn("Updated workspace.py successfully.", brief)
        self.assertIn("on screen", brief.lower())
        self.assertNotIn("print('hi')", brief)
        self.assertNotIn("https://", brief)

        full = to_spoken_summary(reply, mode="full")
        self.assertIn("All tests passed!", full)
        self.assertNotIn("```", full)

    def test_sentence_splitting_and_streaming_tts(self) -> None:
        self.assertEqual(split_sentences("First. Second! Third?"), ["First.", "Second!", "Third?"])

        kokoro = KokoroTTS(pipeline=_FakeKokoroPipeline())
        piper = PiperTTS(voice=_FakePiperVoice())
        self.assertIsInstance(kokoro, TextToSpeech)
        self.assertIsInstance(piper, TextToSpeech)

        k_chunks = list(kokoro.stream("Done editing. Details follow in chat.", mode="brief"))
        self.assertEqual(len(k_chunks), 2)
        self.assertEqual(k_chunks[0].text, "Done editing.")
        self.assertEqual(k_chunks[1].text, "The rest is on screen.")
        self.assertEqual(k_chunks[0].samples, [0.1, 0.2])

        p_samples, p_sr = piper.synthesize("Ready.")
        self.assertEqual(p_samples, [0.3, 0.4])
        self.assertEqual(p_sr, 22_050)


if __name__ == "__main__":
    unittest.main()
