"""Short-lived GLiDE text provider for Studio's loopback System One connection."""
from importlib.util import find_spec
import json
from pathlib import Path
import secrets
import signal
import socket
import sys
from http.server import BaseHTTPRequestHandler, HTTPServer

REVISION = "34f575d63c5c8fdc608e59cd8bcc649064904835"
ROOT = Path.home() / ".cache/huggingface/hub/models--fastino--GLiDE-0.8B/snapshots" / REVISION


class Glide:
    name = "glide-0.8b"
    root = ROOT
    filename = "model-00001-of-00001.safetensors"

    def __init__(self):
        import mlx.core as mx
        # Import only the model package in this isolated child. The mlx_lm top-level
        # entry point also imports generation, Transformers and PyTorch.
        sys.path.insert(0, str(Path(find_spec("mlx_lm").origin).parent))
        try:
            from models.qwen3_5 import Model, ModelArgs
        finally:
            sys.path.pop(0)
        from tokenizers import Tokenizer
        mx.set_cache_limit(64 * 1024**2)
        self.config = json.loads((self.root / "decision_config.json").read_text())
        self.tokenizer = Tokenizer.from_file(str(self.root / "tokenizer.json"))
        model = Model(ModelArgs.from_dict(json.loads((self.root / "config.json").read_text())))
        weights = mx.load(str(self.root / self.filename))
        if "language_model.embed_tokens.weight" in weights:
            # Qwen3_5Model omits the outer "model." prefix and includes unused vision layers.
            weights = {"model." + k: v for k, v in weights.items() if k.startswith("language_model.")}
        weights = model.sanitize(weights)
        model.load_weights(list(weights.items()), strict=True)
        model.eval()
        self.net = model.model
        self.head = mx.load(str(self.root / "readout.safetensors"))["weight"]
        mx.eval(self.net.parameters(), self.head)

    def encode(self, state, q):
        # Fastino quick-empty-think-medium-v1, text-only choice and noul.
        options = q["criteria"]
        keys = ["true", "false"] if q["type"] == "noul" else list(options)
        lines = [f"({code}) {k}: {options[k]}" if k != options[k] else f"({code}) {k}"
                 for code, k in zip(self.config["codes"], keys)]
        prompt = ("<|im_start|>user\nContext:\n" + json.dumps(state, ensure_ascii=False)
                  + "\n\nQuestion: " + q["instructions"] + "\n\nOptions:\n" + "\n".join(lines)
                  + "\n\nThink it through briefly, then answer with the option letter only."
                  + "<|im_end|>\n<|im_start|>assistant\n<think>\n\n</think>\n\nAnswer: (")
        return keys, self.tokenizer.encode(prompt, add_special_tokens=False).ids

    def decide(self, state, questions):
        import mlx.core as mx
        answers, tokens = {}, 0
        for name, q in questions.items():
            keys, ids = self.encode(state, q)
            tokens += len(ids)
            x = self.net.embed_tokens(mx.array([ids]))
            # Full attention is bidirectional. Each question is unpadded, with no KV cache.
            for layer in self.net.layers:
                x = layer(x, mask=None, cache=None)
            last = self.net.norm(x[:, -1]).astype(self.head.dtype)
            logits = (last @ self.head.T)[0, :len(keys)].astype(mx.float32)
            probs = mx.softmax(logits / self.config["temperature"]).tolist()
            scores = dict(zip(keys, probs))
            if q["type"] == "noul":
                answers[name] = dict(type="noul", noul=scores["true"], confidence=abs(scores["true"] - .5) * 2)
            else:
                top = max(scores, key=scores.get)
                answers[name] = dict(type="choice", choice=top, probabilities=scores,
                                     confidence=scores[top] - sorted(probs)[-2])
        return dict(model=self.name, answers=answers, usage=dict(input_tokens=tokens, output_tokens=0))


class Handler(BaseHTTPRequestHandler):
    timeout = 4

    def log_message(self, *args):
        pass

    def do_POST(self):
        try:
            self.respond()
        except (KeyError, TypeError, ValueError, AttributeError):
            self.send_error(400)

    def respond(self):
        if self.path != "/v1/systemone" or not 0 < int(self.headers.get("Content-Length", 0)) <= 32768:
            return self.send_error(400)
        data = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        state = data["state"]
        if data["model"] != engine.name or not secrets.compare_digest(state.pop("_ticket", ""), ticket):
            return self.send_error(403)
        if set(state) != {"utterance"} or set(data["questions"]) != {"category", "attention"}:
            return self.send_error(400)
        signal.alarm(45)
        body = json.dumps(engine.decide(state, data["questions"]), allow_nan=False).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)
        signal.alarm(30)


# Live uses anonymous pipes. No Studio account, HTTP connection or Gmail state.
def live(engine, request):
    labels = {"wait": "No clear single supported command",
              "left": "Move this window to the left half of the screen",
              "right": "Move this window to the right half of the screen",
              "center": "Center this window", "maximize": "Maximize this window",
              "down": "Scroll down", "up": "Scroll up", "search": "Focus the search field"}
    options = {k: v for k, v in labels.items() if k == "wait" or k in request["actions"]}
    state = {"utterance": request["text"], "ui": request["actions"], "screen_changed": request["changes"] > 0}
    question = {"type": "choice", "criteria": options, "instructions":
                "Which action on the current Mac window did the user explicitly request? If absent or ambiguous choose wait."}
    return engine.decide(state, {"action": question})["answers"]["action"]


def classify(model, cmd):
    criteria = {v["id"]: v["description"] for v in cmd["choices"]}
    if not 2 <= len(criteria) <= len(model.config["codes"]) or len(criteria) != len(cmd["choices"]):
        raise ValueError("Invalid GLiDE choices.")
    q = dict(type="choice", criteria=criteria, instructions=cmd["hints"])
    result = model.decide({"utterance": cmd["transcript"]}, {"choice": q})
    return dict(result["answers"]["choice"], model=result["model"])


if __name__ == "__main__" and sys.argv[1:] == ["--choices"]:
    signal.alarm(45)
    model = Glide()
    for line in sys.stdin:
        signal.alarm(30)
        print(json.dumps(classify(model, json.loads(line)), allow_nan=False), flush=True)
elif __name__ == "__main__" and sys.argv[1:] == ["--live"]:
    signal.alarm(30)
    model = Glide()
    for line in sys.stdin:
        signal.alarm(10)
        print(json.dumps(live(model, json.loads(line)), allow_nan=False), flush=True)
        signal.alarm(30)
elif __name__ == "__main__":
    signal.alarm(60)
    with HTTPServer(("127.0.0.1", 8765), Handler, bind_and_activate=False) as server:
        server.socket.close()
        server.socket = socket.socket(fileno=int(sys.argv[1]))
        engine = Glide()
        ticket = secrets.token_hex(24)
        print(ticket, flush=True)
        signal.alarm(30)
        server.serve_forever()
