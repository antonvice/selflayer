import sys
from pathlib import Path
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import translation


class TranslationTests(unittest.TestCase):
    def test_direction(self):
        for text in ("investigate", "What's the ETA?", "hello мир"):
            self.assertEqual(translation.direction(text), "en_ru")
        for text in ("расследовать", "Ёж", "Открой API"):
            self.assertEqual(translation.direction(text), "ru_en")

    def test_non_words_and_limits(self):
        for text in ("", "  ", "123!", None, "a" * 501):
            with self.assertRaises(ValueError):
                translation.direction(text)
        self.assertEqual(translation.direction("я"*500), "ru_en")

    @unittest.skipUnless(translation.PYTHON.exists(), "requires installed Argos models")
    def test_both_directions_in_one_worker(self):
        try:
            for source,target in [("investigate","расследовать"), ("расследовать","investigate")]:
                response = translation.translate(source)
                self.assertEqual(response["results"][0], target)
                self.assertEqual(len(set(response["results"])), len(response["results"]))
        finally:
            p = translation._process
            if p:
                p.stdin.close()
                p.wait(timeout=10)
                p.stdout.close()
