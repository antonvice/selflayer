"""Offline, short-lived MLX second pass for Selflayer's unread inbox."""
import json
from pathlib import Path
import signal
import sys

ROOT = (Path.home() / ".cache/huggingface/hub/models--pratikgx--NVIDIA-Nemotron-3.5-Decision-8B-mlx-4bit"
        / "snapshots/3aee4c192048f2037b9acad984ced5619d25fbd2")


class Nemotron:
    def __init__(self):
        from jinja2.sandbox import ImmutableSandboxedEnvironment
        from mlx_lm.utils import load_model
        from tokenizers import Tokenizer

        self.tokenizer = Tokenizer.from_file(str(ROOT / "tokenizer.json"))
        self.render = ImmutableSandboxedEnvironment().from_string((ROOT / "decision_template.jinja").read_text()).render
        self.config = json.loads((ROOT / "decision.json").read_text())
        self.model, config = load_model(ROOT, trust_remote_code=False)
        if config["is_causal"] or self.config["decision_attention_layout"] != "state_sees_own_question":
            raise ValueError("Incompatible Nemotron attention layout")
        self.rope = config["rope_parameters"]

    def encode(self, text):
        return self.tokenizer.encode(text, add_special_tokens=False).ids

    def score(self, prefix, question):
        import mlx.core as mx
        from mlx_lm.models.ministral3 import _get_llama_4_attn_scale

        kind = question["type"]
        criteria = question["criteria"]
        labels = list(criteria) if kind == "choice" else self.config["noul_options"]
        codes = self.config["labels"][kind][:len(labels)]
        options = [dict(code=c, label=k, meaning=criteria[k]) for c, k in zip(codes, labels)]
        suffix = ", " + json.dumps(dict(question=question["instructions"], options=options), ensure_ascii=False)[1:]
        ids = prefix + self.encode(self.render(decision_part="question", decision_content=suffix))
        candidates = [self.encode(code) for code in codes]
        mark = self.config["readout_token_id"]
        if (ids[-1] != mark or ids.count(mark) != 1 or ids.count(self.config["state_end_token_id"]) != 1
                or any(len(code) != 1 for code in candidates) or len(ids) > 4096):
            raise ValueError("Invalid decision input")

        # This checkpoint reads both directions. Normal causal generation changes its scores.
        net = self.model.model
        h = net.embed_tokens(mx.array([ids]))
        scale = _get_llama_4_attn_scale(len(ids), 0, self.rope["llama_4_scaling_beta"],
                                       self.rope["original_max_position_embeddings"]).astype(h.dtype)
        for layer in net.layers:
            h = layer(h, scale, None, None)
        logits = self.model.lm_head(net.norm(h[:, -1:]))[0, 0]
        scores = mx.softmax(logits[mx.array([c[0] for c in candidates])].astype(mx.float32)).tolist()
        probabilities = dict(zip(labels, scores))
        if kind == "noul":
            return dict(type=kind, noul=probabilities["true"])
        return dict(type=kind, choice=max(probabilities, key=probabilities.get), probabilities=probabilities)

    def decide(self, utterance, questions):
        state = json.dumps({"state": {"utterance": utterance}}, ensure_ascii=False)[:-1]
        prefix = self.encode(self.render(decision_part="state", decision_content=state))
        prefix.append(self.config["state_end_token_id"])
        answers = {key: self.score(prefix, q) for key, q in questions.items()}
        return dict(model="nemotron-3.5-decision-8b", answers=answers)


if __name__ == "__main__":
    engine = None
    signal.alarm(30)
    for line in sys.stdin:
        signal.alarm(85)
        request = json.loads(line)
        engine = engine or Nemotron()
        result = engine.decide(request["utterance"], request["questions"])
        print(json.dumps(result, allow_nan=False), flush=True)
        signal.alarm(30)
