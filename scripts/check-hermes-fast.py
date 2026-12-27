"""Exercise installed Hermes's Telegram turn loop in a disposable profile, without a Telegram connection."""

import argparse
import json
import os
from pathlib import Path
import secrets
import shutil
import sqlite3
import sys
import tempfile
import time
from unittest.mock import patch
from setup_studio import HERMES_MODEL


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    providers = parser.add_mutually_exclusive_group()
    providers.add_argument("--app-bridge", action="store_true", help="Run compact questions through the running Selflayer 4B engine")
    parser.add_argument("--direct-samples",type=int,default=1,choices=range(1,21),metavar="1..20")
    parser.add_argument("--after-tool",action="store_true",help="Use an explicit quick question after a previous file-tool conversation")
    parser.add_argument("--real-tool",action="store_true",help="Follow two generated files using Hermes tools, in English and Russian")
    parser.add_argument("--model", help="Override the default local Hermes model")
    providers.add_argument("--live", action="store_true", help="Send one synthetic compact question to local Studio")
    parser.add_argument("--arithmetic-samples", type=int, default=1, choices=range(1,51), metavar="1..50",
                        help="Time independent arithmetic sessions without calling a model")
    args = parser.parse_args()
    if not args.model:
        args.model = "unsloth/Qwen3.5-4B-GGUF" if args.app_bridge else HERMES_MODEL
    source = Path(__file__).resolve().parents[1] / "integrations/hermes/whisperpunk-fast"
    # Activate the already installed dependency generation before changing the data root.
    # Otherwise Hermes will provision a second environment in the temporary test profile.
    import hermes_bootstrap  # noqa: F401
    with tempfile.TemporaryDirectory(prefix="whisperpunk-hermes-check-") as path:
        home = Path(path)
        persona = "You are Fixture Selfie. Keep explanations short and clear."
        (home / "SOUL.md").write_text(persona)
        os.chdir(home)
        os.environ.update(HERMES_HOME=path, HERMES_CWD=path, HF_HUB_OFFLINE="1")
        shutil.copytree(source, home / "plugins" / source.name)
        (home / "config.yaml").write_text("plugins:\n  enabled: [whisperpunk-fast]\n")
        from hermes_cli.plugins import discover_plugins, get_plugin_manager, has_middleware
        from hermes_state import SessionDB
        from openai.types.chat import ChatCompletion
        from run_agent import AIAgent

        discover_plugins()
        if not all(has_middleware(k) for k in ("llm_request", "llm_execution")):
            raise RuntimeError("The installed Hermes runtime did not register Selflayer's middleware.")
        db = SessionDB(home / "test.db")
        base = "http://127.0.0.1:8888/v1"
        key = (Path.home() / ".unsloth/studio/auth/whisperpunk-inference.key").read_text().strip() if args.live or args.real_tool else "fixture"
        fixture = home / "sample.txt"
        nonce = "LARCH-" + secrets.token_hex(4)
        fixture.write_text(nonce)
        def response(content=None, calls=None):
            message = {"role": "assistant", "content": content}
            if calls:
                message["tool_calls"] = calls
            return ChatCompletion(id="fixture", object="chat.completion", created=1, model="fixture",
                                  choices=[{"index": 0, "message": message, "finish_reason": "tool_calls" if calls else "stop"}])

        cases = [("arithmetic", f"what is {6+i}x7") for i in range(args.arithmetic_samples)]
        if args.real_tool:
            cases.extend([("tool", f"Read {fixture}, then read the file named inside it. Return only the marker from the second file."),
                          ("tool", f"Прочитай файл {fixture}, затем прочитай файл, путь к которому указан внутри. Верни только код из второго файла.")])
        else:
            cases.append(("tool", f"Read the marker in {fixture}. Return only the marker."))
        standalone="Explain binary search in one sentence"
        cases.extend([("direct", ("quick: " if args.after_tool else "")+standalone)] * args.direct_samples)
        samples = []
        for number, (case, question) in enumerate(cases):
            session = f"fixture-{case}-{number}"
            if case == "tool" and args.real_tool:
                target = home / (secrets.token_hex(4) + ".txt")
                nonce = "LARCH-" + secrets.token_hex(4)
                target.write_text(nonce)
                fixture.write_text(str(target))
            agent = AIAgent(base_url=base, api_key=key, model=args.model,
                            provider="custom", api_mode="chat_completions", platform="telegram",
                            session_id=session, session_db=db, enabled_toolsets=["file"],
                            skip_memory=True, skip_context_files=False, skip_background_review=True,
                            max_tokens=128 if args.real_tool and case=="tool" else None,
                            max_iterations=4, quiet_mode=True)
            seen = []
            completed_tool_stages=[]
            original_stream = agent._interruptible_streaming_api_call
            def provider(request, **kwargs):
                functions = [t["function"]["name"] for t in request.get("tools", [])]
                chars = sum(len(str(m.get("content") or "")) for m in request["messages"])
                seen.append({"tool_count": len(functions), "message_chars": chars})
                if case == "arithmetic":
                    raise AssertionError("Arithmetic reached the provider")
                if case == "direct":
                    assert not args.app_bridge, "The 4B bridge fell back to the configured provider"
                    assert not functions and persona in request["messages"][0]["content"] and chars < 300, seen
                    return original_stream(request, **kwargs) if args.live else response("Halve the search space.")
                assert "read_file" in functions, functions
                if args.real_tool:
                    # Provider retries can repeat the same request before any tool has run.
                    results = [str(m.get("content")) for m in request["messages"] if m.get("role")=="tool"]
                    assert len(results) == len(completed_tool_stages)
                    if results:
                        assert str(target) in results[0], "Missing first file result"
                    if len(results) == 2:
                        assert nonce in results[1], "Missing marker"
                    got=original_stream(request,**kwargs)
                    calls=got.choices[0].message.tool_calls or []
                    if len(results) < 2:
                        # Let the model choose. Only the synthetic file read may reach the real tool.
                        assert len(calls)==1 and calls[0].function.name=="read_file", "Expected one file read"
                        path=Path(json.loads(calls[0].function.arguments)["path"])
                        assert path.resolve()==(fixture, target)[len(results)].resolve(), "The model did not select the generated file"
                        completed_tool_stages.append("read")
                    else:
                        assert not calls, "A third file operation is unnecessary"
                        completed_tool_stages.append("answer")
                    return got
                if len(seen) == 1:
                    return response(calls=[{"id": "read-fixture", "type": "function", "function": {
                        "name": "read_file", "arguments": json.dumps({"path": str(fixture)})}}])
                assert any(m.get("role") == "tool" and nonce in str(m.get("content")) for m in request["messages"])
                return response(nonce)
            try:
                start = time.monotonic()
                first_visible = []
                def visible(chunk):
                    if isinstance(chunk, str) and chunk.strip() and not first_visible:
                        first_visible.append(round(time.monotonic() - start, 3))
                # Only the live fixture may load a model. The other cases still exercise Hermes's tool loop.
                plugin = get_plugin_manager()._middleware["llm_execution"][-1]
                plugin_module = sys.modules[plugin.__module__]
                use_studio=(args.live and case=="direct") or (args.real_tool and case=="tool")
                warm = plugin_module.prepare_model if use_studio else lambda _model: None
                real_bridge=plugin_module.bridge
                def compact(body):
                    assert body==standalone, "Context or file content reached the compact request"
                    return real_bridge(body) if args.app_bridge else None
                prior=None
                if args.after_tool and case=="direct":
                    prior=[{"role":"user","content":"Read my sample file."},
                           {"role":"assistant","content":None,"tool_calls":[{"id":"prior-read","type":"function","function":{"name":"read_file","arguments":json.dumps({"path":str(fixture)})}}]},
                           {"role":"tool","tool_call_id":"prior-read","content":nonce},
                           {"role":"assistant","content":"The marker was "+nonce}]
                with patch.object(plugin_module,"bridge",compact), patch.object(plugin_module, "prepare_model", warm), patch.object(agent, "_interruptible_streaming_api_call", provider), patch.object(agent, "_interruptible_api_call", provider):
                    result = agent.run_conversation(question, conversation_history=prior,stream_callback=visible)
                elapsed = round(time.monotonic() - start, 3)
                answer = result.get("final_response") or ""
                assert (answer.strip() == str((6+number)*7) and not seen if case == "arithmetic" else
                        answer.strip() == nonce and (completed_tool_stages==["read","read","answer"] if args.real_tool else len(seen)==2) if case == "tool" else
                        any(term in answer.casefold() for term in ("halv", "half", "sorted")) and len(seen) == (0 if args.app_bridge else 1)), (case, seen, result.get("error"))
                with sqlite3.connect(home / "test.db") as read:
                    saved = read.execute("SELECT role, content FROM messages WHERE session_id=? ORDER BY id", (session,)).fetchall()
                    usage = read.execute("SELECT input_tokens,output_tokens FROM sessions WHERE id=?", (session,)).fetchone()
                assert any(role == "user" and question in (text or "") for role, text in saved), case
                assert any(role == "assistant" and answer.strip() in (text or "") for role, text in saved), case
                print(json.dumps({"case": case, "language": "ru" if question.startswith("Прочитай") else "en",
                                  "seconds": elapsed, "first_delta_seconds": next(iter(first_visible), None),
                                  "recorded_tokens": usage, "provider_calls": seen,
                                  "persisted": True, "real_model": (case == "direct" and (args.live or args.app_bridge)) or (case=="tool" and args.real_tool),
                                  "engine": "Selflayer 4B" if case=="direct" and args.app_bridge else None}), flush=True)
                if case == "arithmetic":
                    samples.append(elapsed)
            finally:
                agent.close()
        if len(samples) > 1:
            from math import ceil
            from statistics import median
            print(json.dumps({"arithmetic_samples":len(samples),"p50_s":median(samples),
                              "p95_s":sorted(samples)[ceil(.95*len(samples))-1],"model_calls":0}))


if __name__ == "__main__":
    main()
