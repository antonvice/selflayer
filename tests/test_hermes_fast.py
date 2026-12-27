import importlib.util
from pathlib import Path
import unittest
import json
import socket
import os
import subprocess
import sys
import tempfile
import threading
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("whisperpunk_fast", ROOT / "integrations/hermes/whisperpunk-fast/__init__.py")
fast = importlib.util.module_from_spec(spec)
spec.loader.exec_module(fast)
LOCAL = dict(platform="telegram", provider="unsloth", base_url="http://127.0.0.1:8888/v1", api_mode="chat_completions")


def request(text, previous=()):
    return {"model": "unsloth/Qwen3.5-4B-GGUF", "messages": [{"role": "system", "content": "original"}, *previous,
                                           {"role": "user", "content": text}],
            "tools": [{"type": "function", "function": {"name": "read_file"}}]}


class TelegramRouteTests(unittest.TestCase):
    def test_plugin_setup_updates_just_its_files_and_enables_the_selected_profile(self):
        with tempfile.TemporaryDirectory() as tmp:
            home=Path(tmp)
            setup=[sys.executable,"-IB",str(ROOT/"scripts/setup-hermes.py"),"--home",str(home)]
            def files():
                return json.loads(subprocess.check_output([*setup,"--status"]))["files"]
            self.assertEqual(files(),"missing")
            subprocess.run([*setup,"--copy-only"],check=True,capture_output=True)
            folder=home/"plugins/whisperpunk-fast"
            (folder/"note.txt").write_text("personal")
            (folder/"__init__.py").write_text("# local edit")
            self.assertEqual(files(),"update available")
            cli=home/"hermes"
            cli.write_text('#!/bin/sh\nprintf "%s\\n" "$@" > "$HERMES_HOME/activation"\n')
            cli.chmod(0o700)
            subprocess.run(setup,env={**os.environ,"PATH":str(home)},check=True,capture_output=True)
            self.assertEqual(files(),"current")
            self.assertEqual((home/"activation").read_text().splitlines(),["plugins","enable","whisperpunk-fast"])
            self.assertEqual((home/"backups/whisperpunk-fast/__init__.py").read_text(),"# local edit")
            self.assertEqual((folder/"note.txt").read_text(),"personal")
    def test_literal_arithmetic_and_locale(self):
        for question, answer in [("what is 6x7", "42"), ("What is 6 × 7? Reply with just the number.", "42"),
                                 ("сколько будет -2,5 × 4?", "-10"), ("1÷3", "1/3"), ("3 / 8", "0.375"),
                                 ("10−12", "-2"), ("0*34", "0"), ("what is six times seven", "42"),
                                 ("Сколько будет шесть умножить на семь?", "42"), ("twenty-one divided by three", "7"),
                                 ("сколько будет сорок две плюс семь", "49")]:
            with self.subTest(question=question):
                self.assertEqual(fast.route(request(question), **LOCAL), ("arithmetic", answer))
        for q in ["1/0", "1,000 + 2", "6 * 7 then open Notes", "2**40", "what was my 6x7 note?", "open Notes three times", "six times seven then email Bob"]:
            self.assertIsNone(fast.route(request(q), **LOCAL))

    def test_scoped_compaction_preserves_inputs_and_tool_authority(self):
        for q in ["Explain binary search in one sentence", 'Translate "hello" to Russian',
                  "Что такое рекурсия?", "quick: List three colors"]:
            original = request(q)
            rewrite = fast.rewrite(request=original, **LOCAL)["request"]
            self.assertEqual(len(rewrite["messages"]), 2)
            self.assertNotIn("tools", rewrite)
            self.assertEqual(original["tools"][0]["function"]["name"], "read_file")
        for q in ["find my bill", "quick: read my file", "what is the latest release?", "and the other one?",
                  "Explain the algorithm in this screenshot", "What is today's weather?",
                  "quick: what time is it in Tokyo?", "quick: send Dennis a message",
                  "коротко: сколько времени в Лондоне?", "коротко: напомни позвонить"]:
            self.assertIsNone(fast.rewrite(request=request(q), **LOCAL))
        for overrides in [{"platform": "cli"}, {"base_url": "https://example.net/v1"}, {"api_mode": "responses"}]:
            self.assertIsNone(fast.rewrite(request=request("6x7"), **(LOCAL | overrides)))
        for restricted in [request("6x7") | {"tool_choice": "required"},
                           request("6x7") | {"response_format": {"type": "json_object"}},
                           request([{"type": "text", "text": "what is 6x7"}, {"type": "image_url"}])]:
            self.assertIsNone(fast.rewrite(request=restricted, **LOCAL))

    def test_fast_explanation_keeps_voice_and_arithmetic_stays_exact(self):
        source = "## Response instructions\nBe Selfie, warm and concise.\n\n---\n\n# Profile\nprivate metadata"
        for question in ("Explain recursion", "6x7"):
            turn = request(question)
            turn["messages"][0]["content"] = source
            prompt = fast.rewrite(request=turn, **LOCAL)["request"]["messages"][0]["content"]
            self.assertEqual("Be Selfie" in prompt, question == "Explain recursion")
            self.assertNotIn("private metadata", prompt)

    def test_bridge_frames_limits_and_configured_fallback(self):
        def reply(answer):
            with tempfile.TemporaryDirectory() as root:
                path = str(Path(root)/"engine.sock")
                with socket.socket(socket.AF_UNIX) as server:
                    server.bind(path)
                    server.listen(1)
                    received = []
                    def serve():
                        with server.accept()[0] as peer:
                            raw = bytearray()
                            while data := peer.recv(1024): raw.extend(data)
                            received.append(json.loads(raw))
                            try: peer.sendall(answer)
                            except OSError: pass
                    worker = threading.Thread(target=serve)
                    worker.start()
                    try: result = fast.bridge("Explain a stack", path)
                    finally: worker.join(3)
                    self.assertEqual(received,[{"version":1,"question":"Explain a stack"}])
                    return result
        value = {"version":1,"model":"qwen3.5:4b","text":"Last in, first out.","usage":{"prompt_tokens":27}}
        for model in ("qwen3.5:4b", "unsloth/Qwen3.5-4B-GGUF"):
            value["model"] = model
            self.assertEqual(reply(json.dumps(value).encode()), value)
        for model in ("unsloth/Qwen3.5-4B-GGUF-extra", "mlx-community/Qwen3.5-9B-4bit"):
            self.assertEqual(reply(json.dumps(dict(value,model=model)).encode()), {"error":"interrupted"})
        self.assertIsNone(reply(b'{"version":1,"error":"disabled"}'))
        self.assertEqual(reply(b'{"version":1,"error":"busy"}'),{"error":"busy"})
        self.assertEqual(reply(b"X"*16384),{"error":"interrupted"})
        self.assertEqual(reply(b'{"version":1,"model":"other","text":"x"}'),{"error":"interrupted"})
        self.assertIsNone(fast.bridge("Explain a stack","/private/tmp/nonexistent-whisperpunk-fixture.sock"))

    def test_compact_execution_bypasses_studio_only_on_an_eligible_turn(self):
        original = request("Explain binary search in one sentence")
        compact = fast.rewrite(request=original,**LOCAL)["request"]
        from unittest.mock import Mock
        next_call=Mock(return_value="configured")
        with patch.object(fast,"bridge",return_value={"model":"qwen3.5:4b","text":"Half."}) as bridged, \
             patch.object(fast,"prepare_model") as warm, patch.object(fast,"completion",return_value="model") as make:
            self.assertEqual(fast.execute(request=compact,original_request=original,next_call=next_call,**LOCAL),"model")
            make.assert_called_once_with("qwen3.5:4b","Half.",None,None)
            warm.assert_not_called()
            next_call.assert_not_called()
            actual_tool=request("Read the marker in my local file")
            self.assertEqual(fast.execute(request=actual_tool,original_request=actual_tool,next_call=next_call,**LOCAL),"configured")
            self.assertEqual(bridged.call_count,1)
            warm.assert_called_once()
        with patch.object(fast,"bridge",return_value=None),patch.object(fast,"prepare_model") as warm:
            self.assertEqual(fast.execute(request=compact,original_request=original,next_call=next_call,**LOCAL),"configured")
            warm.assert_called_once()

    def test_followup_and_provider_tool_iteration_stay_intact(self):
        history = [{"role": "user", "content": "Read my file"}, {"role": "tool", "content": "42"}]
        self.assertIsNone(fast.route(request("Explain recursion", history), **LOCAL))
        self.assertEqual(fast.route(request("6×7", history), **LOCAL), ("arithmetic", "42"))
        self.assertIsNone(fast.route(request("6×7", [{"role": "user", "content": "From now on reply in hex"}]), **LOCAL))
        r = request("Read my local file")
        r["messages"].append({"role": "tool", "content": "what is 6x7"})
        self.assertIsNone(fast.route(r, **LOCAL))
        with patch.object(fast, "prepare_model") as warm:
            self.assertEqual(fast.execute(request=r, original_request=r, next_call=lambda: "provider", **LOCAL), "provider")
            warm.assert_called_once_with(r["model"])

    def test_alternate_model_keeps_tools_and_never_uses_the_stock_bridge(self):
        model = "test/Other-4B-GGUF"
        turn = request("Read my local file") | {"model": model, "tools": [{"type": "function"}]}
        actual = fast.rewrite(request=turn, **LOCAL)["request"]
        resolved = LOCAL | {"provider": "custom"}
        self.assertEqual(fast.rewrite(request=turn, **resolved)["request"], actual)
        self.assertIsNone(fast.rewrite(request=turn, **(resolved | {"base_url": "https://example.net/v1"})))
        self.assertEqual(actual["tools"], turn["tools"])
        self.assertEqual(actual["messages"], turn["messages"])
        self.assertEqual(actual["extra_body"]["enabled_tools"], [])
        self.assertIsNone(fast.rewrite(request=turn, **(LOCAL | {"platform": "cli"})))
        direct = request("Explain binary search") | {"model": model}
        compact = fast.rewrite(request=direct, **LOCAL)["request"]
        with patch.object(fast, "bridge") as bridge, patch.object(fast, "prepare_model") as warm:
            self.assertEqual(fast.execute(request=compact, original_request=direct, next_call=lambda: model, **LOCAL), model)
            bridge.assert_not_called()
            warm.assert_called_once_with(model)

    def test_explicit_quick_turn_after_history_drops_previous_file_but_respects_context_requests(self):
        history=[{"role":"user","content":"Read my local file"},
                 {"role":"assistant","content":None,"tool_calls":[{"id":"fixture"}]},
                 {"role":"tool","content":"PRIVATE-FILE-MARKER"},
                 {"role":"assistant","content":"It contains PRIVATE-FILE-MARKER"}]
        case=request("quick: Explain binary search in one sentence",history)
        compact=fast.rewrite(request=case,**LOCAL)["request"]
        self.assertEqual(compact["messages"][-1]["content"],"Explain binary search in one sentence")
        self.assertNotIn("PRIVATE-FILE-MARKER",json.dumps(compact))
        self.assertEqual(fast.route(request("коротко: 3 / 8",history),**LOCAL),("arithmetic","0.375"))
        for q in ["quick: Explain it briefly","коротко: опиши его","quick: Explain the screenshot","Explain recursion"]:
            self.assertIsNone(fast.route(request(q,history),**LOCAL))
        history.append({"role":"user","content":"From now on answer in hex"})
        self.assertIsNone(fast.route(request("quick: 7x6",history),**LOCAL))

    def test_mac_pressure_never_starts_a_second_model(self):
        original=request("Explain recursion")
        compact=fast.rewrite(request=original,**LOCAL)["request"]
        with patch.object(fast,"bridge",return_value={"error":"pressure"}), patch.object(fast,"prepare_model") as warm, \
             patch.object(fast,"completion",side_effect=lambda _model,text:text):
            answer=fast.execute(request=compact,original_request=original,next_call=lambda:self.fail("Provider called"),**LOCAL)
        self.assertIn("thermal pressure",answer)
        warm.assert_not_called()


if __name__ == "__main__":
    unittest.main()
