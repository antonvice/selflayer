import io
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import studio_api as studio


class Providers(unittest.TestCase):
    def test_local_routing_reads_current_profile_and_keeps_studio_key_private(self):
        with tempfile.TemporaryDirectory() as folder, patch.dict(os.environ, {
            "WHISPERPUNK_MODELS": str(Path(folder) / "models"),
            "UNSLOTH_API_KEY": "local-test-only",
        }):
            config = Path(folder) / "chat.json"
            self.assertEqual(studio.local_route(), ("http://127.0.0.1:8080/v1", "qwen3.5-4b", "blazer"))
            for runtime in ("blazer", "ollama", "openai"):
                config.write_text(json.dumps(dict(runtime=runtime, model="example", endpoint="http://localhost:12345/v1/")))
                reply = io.BytesIO(b'{"choices":[{"message":{"content":"42"}}]}')
                with patch.object(studio.CLIENT, "open", return_value=reply) as send:
                    self.assertEqual(studio.voice_answer("How much?"), "42")
                    req = send.call_args.args[0]
                    self.assertEqual(req.full_url, "http://127.0.0.1:12345/v1/chat/completions")
                    self.assertFalse(req.has_header("Authorization"))
                    self.assertEqual(json.loads(req.data)["model"], "example")
            config.write_text(json.dumps(dict(runtime="gemini", model="gemini", endpoint="https://example.org")))
            self.assertIsNone(studio.local_route())
            config.write_text(json.dumps(dict(runtime="openai", model="test", endpoint="http://example.org")))
            with self.assertRaises(ValueError):
                studio.local_route()

    def test_speech_override_bypasses_studio_without_replacing_the_default(self):
        with patch.object(studio, "request", side_effect=AssertionError("Studio called")), \
                patch.object(studio.speech_server, "decode", return_value={"text": "Hello world."}) as send, \
                patch.object(studio, "language_scores", return_value=[{"en": 1.0}]):
            route = ("http://127.0.0.1:12345/v1/audio/transcriptions", "test")
            self.assertEqual(studio.transcribe(bytes(320), "en", route), "Hello world.")
            _, target, wav, language = send.call_args.args
            self.assertEqual(target, route)
            self.assertEqual(wav[:4], b"RIFF")
            self.assertEqual(language, "en")
