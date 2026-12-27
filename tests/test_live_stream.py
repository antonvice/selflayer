import json
from unittest.mock import patch, MagicMock
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from live_planner import CHROME, CALC, stream_plan
from studio_api import read_live_stream, StudioError, request


class LiveStream(unittest.TestCase):
    def setUp(self):
        self.cmd = dict(state=dict(app=CALC, apps={CHROME:"Google Chrome", CALC:"Calculator"},
                                   actions=[]), text="Open Chrome and click Filters")

    def test_lead_only_after_complete_explicit_app(self):
        events = []
        def generate(system, context, preview):
            def events_stream():
                for part in ['{"steps":[["focus","Chro', 'me"],', '["click","Filters"]]}']:
                    yield b'data: ' + json.dumps({"choices":[{"delta":{"content":part}}]}).encode()
                    self.assertEqual(events, [] if part.endswith('Chro') else [CHROME])
                yield b'data: [DONE]'
            return json.loads(read_live_stream(events_stream(), preview)["choices"][0]["message"]["content"])
        result = stream_plan(self.cmd, generate, events.append)
        self.assertEqual(result["plan"]["steps"][0], {"focus":CHROME})
        self.assertEqual(len(result["plan"]["steps"]), 2)

    def test_never_guess_or_execute_an_incomplete_stream(self):
        events = []
        def generate(system, context, preview=None):
            if preview:
                preview('{"steps":[["focus","Calculator"],')
            return {"steps":[["focus","Chrome"],["click","Filters"]]}
        stream_plan(self.cmd, generate, events.append)
        self.assertEqual(events, [])
        with self.assertRaises(StudioError):
            read_live_stream([b'data: {"choices":[]}'], events.append)
        with self.assertRaises(StudioError):
            read_live_stream([b'data: {"error":"offline"}'], events.append)

    def test_non_streaming_studio_returns_complete_plan_without_preview(self):
        events = []
        response = MagicMock()
        response.headers = {"Content-Type": "application/json"}
        response.read.return_value = b'{"choices":[{"message":{"content":"complete"}}]}'
        with patch("studio_api.CLIENT.open") as client:
            client.return_value.__enter__.return_value = response
            value = request("/v1/chat/completions", {}, token="", event_stream=True, live_delta=events.append)
        self.assertEqual(value["choices"][0]["message"]["content"], "complete")
        self.assertEqual(events, [])

    def test_no_lead_on_destructive_or_negated_speech(self):
        for text in ["Open Chrome and delete everything", "Do not open Chrome and click Filters"]:
            events = []
            def generate(system, context, preview=None):
                if preview:
                    preview('{"steps":[["focus","Chrome"],')
                return {"steps":[]}
            try:
                stream_plan(dict(self.cmd, text=text), generate, events.append)
            except ValueError:
                pass
            self.assertEqual(events, [])
