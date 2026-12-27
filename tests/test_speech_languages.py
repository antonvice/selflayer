import sys
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import studio_api as studio


class LanguagePolicy(unittest.TestCase):
    def decode(self, responses, scores, language="en_ru"):
        with patch.object(studio, "request", side_effect=responses) as requests, patch.object(
            studio, "language_scores", side_effect=scores
        ):
            text = studio.transcribe(b"\x00\x00", language)
        return text, [call.args[1].get("language") for call in requests.call_args_list]

    def test_missing_label_requires_independent_verification(self):
        for missing in (None, "", "auto"):
            text, hints = self.decode(
                [{"text": "Please open the door.", "language": missing}], [[{"en": .92}]]
            )
            self.assertEqual((text, hints), ("Please open the door.", [None]))

    def test_neither_missing_language_nor_forced_label_licenses_foreign_text(self):
        french = "Je voudrais acheter deux billets."
        text, hints = self.decode(
            [{"text": french}, {"text": french, "language": "en"}, {"text": ""}],
            [[{"fr": .99}], [{"fr": .99}]],
        )
        self.assertIsNone(text)
        self.assertEqual(hints, [None, "en-US", "ru-RU"])

    def test_retry_recovers_allowed_speech_after_wrong_language_tag(self):
        text, _ = self.decode(
            [{"text": "Foreign guess <sl-SI>"}, {"text": ""}, {"text": "Привет, как дела? <ru-RU>"}],
            [[{"ru": .99}]],
        )
        self.assertEqual(text, "Привет, как дела?")

    def test_conflicting_retries_abstain(self):
        text, _ = self.decode(
            [{"text": "你好"}, {"text": "Please open the door."}, {"text": "Закрой окно."}],
            [[{"en": .93}], [{"ru": .99}]],
        )
        self.assertIsNone(text)

    def test_short_ambiguous_name_needs_constrained_confirmation(self):
        text, hints = self.decode(
            [{"text": "Hi!"}, {"text": "Hi.", "language": "en"}],
            [[{"ca": .80}], [{"ca": .80}]],
        )
        self.assertEqual((text, hints), ("Hi!", [None, "en-US"]))

    def test_mixed_languages_borrowed_terms_and_punctuation(self):
        value = "Проверь, пожалуйста, git status."
        text, hints = self.decode([{"text": value}], [[{"ru": .99}, {"id": .32, "en": .26}]])
        self.assertEqual((text, hints), (value, [None]))

    def test_forced_language_uses_supported_locale_and_removes_model_tokens(self):
        self.assertEqual(
            self.decode([{"text": "<ru-RU>Привет<unk>!"}], [[{"ru": .99}]], "ru"),
            ("Привет!", ["ru-RU"]),
        )

    def test_preview_can_recover_but_rejected_segment_never_yields_partial_final(self):
        s = studio.Speech()
        with patch.object(studio, "wav_pcm", side_effect=[bytes(800), bytes(800), b""]), patch.object(
            studio, "transcribe", side_effect=[None, "Hello there."]
        ):
            self.assertEqual(s.handle(dict(op="feed", path="a"))["text"], "")
            self.assertEqual(s.handle(dict(op="feed", path="b"))["text"], "Hello there.")
            self.assertEqual(s.handle(dict(op="finish", path="end"))["text"], "Hello there.")
        with patch.object(studio, "wav_pcm", side_effect=[bytes(8*32000), bytes(800), b""]), patch.object(
            studio, "transcribe", side_effect=[None, "A valid ending.", None]
        ):
            s.handle(dict(op="feed", path="a"))
            s.handle(dict(op="feed", path="b"))
            with self.assertRaisesRegex(studio.StudioError, "recognize"):
                s.handle(dict(op="finish", path="end"))
            self.assertFalse(s.rejected)
            self.assertFalse(s.pending)

    def test_uncertain_fragment_does_not_poison_clear_full_take(self):
        speech = studio.Speech()
        first, tail = bytes(8 * 32000), bytes(800)
        with patch.object(studio, "wav_pcm", side_effect=[first, tail]), patch.object(
            studio, "transcribe", side_effect=[None, "the file.", "Please open the file."]
        ) as decode:
            speech.handle(dict(op="feed", path="first"))
            final = speech.handle(dict(op="finish", path="tail"))
            self.assertEqual(final["text"], "Please open the file.")
            self.assertEqual(decode.call_args.args[0], first + tail)
            self.assertFalse(speech.previous_pcm)

    def test_technical_phrase_can_be_confirmed_despite_wrong_text_guess(self):
        phrase = "Run cargo fmt."
        text, hints = self.decode(
            [{"text": phrase}, {"text": phrase}], [[{"pt": .85}], [{"pt": .85}]]
        )
        self.assertEqual((text, hints), (phrase, [None, "en-US"]))
