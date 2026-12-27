"""Headless Unsloth/MLX training and inference for Selflayer's local voice-intent recipe."""

import argparse
import gc
import hashlib
import json
import os
from pathlib import Path
import re
import sys
import time

RECIPE = Path(__file__).resolve().parent / "recipes/voice-intent.json"


def load_recipe(path=RECIPE):
    return validate_recipe(json.loads(path.read_text()))


def validate_recipe(recipe):
    if not isinstance(recipe,dict) or not isinstance(recipe.get("id"),str) or not re.fullmatch(r"[a-z0-9][a-z0-9_-]{0,63}",recipe["id"]):
        raise ValueError("Use a recipe ID made of 1–64 lowercase letters, numbers, hyphens or underscores.")
    def text(value, limit):
        return isinstance(value,str) and 0 < len(value.strip()) <= limit
    if not text(recipe.get("name"),100):
        raise ValueError("Give the recipe a short name.")
    question=recipe.get("question")
    if not isinstance(question,dict) or question.get("type")!="choice" or not text(question.get("instructions"),1500):
        raise ValueError("Provide a choice question and its instructions.")
    labels=question.get("criteria")
    if not isinstance(labels,dict) or not 2<=len(labels)<=16 or not all(text(k,64) and text(v,256) for k,v in labels.items()):
        raise ValueError("Define 2–16 labeled choices with short descriptions.")
    seen = set()
    for split in ("train", "test"):
        examples = recipe.get(split)
        if not isinstance(examples,list) or not 1<=len(examples)<=512:
            raise ValueError("Provide 1–512 examples in each split.")
        covered=set()
        for pair in examples:
            if not isinstance(pair,list) or len(pair)!=2 or not text(pair[0],2000) or not isinstance(pair[1],str):
                raise ValueError("Each example must contain a short utterance and a label.")
            utterance,label=pair
            key = " ".join(utterance.casefold().split())
            if key in seen or label not in labels:
                raise ValueError("Invalid or duplicate recipe example.")
            seen.add(key)
            covered.add(label)
        if covered != set(labels):
            raise ValueError("Both splits must cover every intent.")
    return recipe


def model_path(recipe):
    cache = Path(os.environ.get("HF_HUB_CACHE") or (Path(os.environ.get("HF_HOME") or Path.home() / ".cache/huggingface") / "hub"))
    return cache / ("models--" + recipe["repo"].replace("/", "--")) / "snapshots" / recipe["revision"] / recipe["folder"]


def available(path):
    return all((path / f).is_file() for f in ("model.safetensors", "rl_agent_config.json", "encoder/config.json", "tokenizer/tokenizer.json", "tokenizer/tokenizer_config.json"))


def checksum(path):
    with path.open("rb") as source:
        return hashlib.file_digest(source, "sha256").hexdigest()


def emit(kind, **details):
    print("WHISPERPUNK " + json.dumps({"event": kind, **details}, ensure_ascii=False, allow_nan=False), flush=True)


def dictation_busy(marker):
    try:
        return time.time() - marker.stat().st_mtime < 180
    except FileNotFoundError:
        return False


def yield_to_dictation():
    marker = os.environ.get("WHISPERPUNK_TRAIN_ACTIVITY")
    while marker and dictation_busy(Path(marker)):
        time.sleep(.2)


def classify(pipe, question, text):
    raw = pipe.answer({"utterance": text}, {"intent": question})["answers"]["intent"]
    return {"intent": raw["choice"], "probabilities": raw["probabilities"]}


def evaluate(pipe, recipe):
    result = {"correct": 0, "total": len(recipe["test"]), "by_intent": {}}
    for text, expected in recipe["test"]:
        yield_to_dictation()
        actual = classify(pipe, recipe["question"], text)["intent"]
        result["correct"] += int(actual == expected)
        item = result["by_intent"].setdefault(expected, {"correct": 0, "total": 0})
        item["correct"] += int(actual == expected)
        item["total"] += 1
    return result


def open_pipeline(recipe, adapter=None):
    from unsloth_zoo.mlx import decision
    base = model_path(recipe)
    if not available(base):
        raise ValueError("Install the multilingual Laya snapshot shown in Train.")
    pipe = decision.load_decision_model(base, compute_dtype="float16")
    if adapter:
        meta = json.loads((adapter / "adapter.json").read_text())
        if (meta["revision"], meta["repo"], meta["folder"], meta["recipe"]) != (recipe["revision"], recipe["repo"], recipe["folder"], recipe["id"]):
            raise ValueError("Adapter and base revision do not match.")
        if checksum(adapter / "trainable.safetensors") != meta["sha256"]:
            raise ValueError("Adapter weights failed their checksum.")
        pipe.model.freeze()
        decision.add_lora_adapters(pipe.model, r=meta["rank"], lora_alpha=meta["rank"], target_modules=["attn.Wqkv"])
        decision.load_trainable(pipe.model, adapter)
    pipe.model.eval()
    return pipe


def train(recipe, directory, steps, rank, checkpoint=None):
    import mlx.core as mx
    from unsloth_zoo.mlx import decision
    from unsloth_zoo.mlx.trainer import MLXDecisionTrainer, MLXTrainingConfig
    directory.mkdir(parents=True, exist_ok=True)
    base = model_path(recipe)
    pipe = open_pipeline(recipe)
    emit("baseline", metrics=evaluate(pipe, recipe))
    question = pipe._parse_questions({"intent": recipe["question"]})[0]
    options = [key for key, _ in question.options]
    items = []
    for text, expected in recipe["train"]:
        ids, markers = pipe._prompt({"utterance": text}, question)
        items.append({"input_ids": ids, "markers": markers, "qtype": decision._TYPES.index("choice"),
                      "target": [float(key == expected) for key in options]})
    pad = pipe.tokenizer.token_to_id("<pad>")
    if pad is None:
        raise ValueError("The recipe tokenizer has no padding token.")
    del pipe
    gc.collect()
    mx.clear_cache()
    network = decision.load_trainable_decision_model(base)
    decision.add_lora_adapters(network, r=rank, lora_alpha=rank, target_modules=["attn.Wqkv"])
    from transformers import TrainerCallback
    class Progress(TrainerCallback):
        def on_train_begin(self, args, state, control, **kwargs):
            yield_to_dictation()
        def on_step_end(self, args, state, control, **kwargs):
            emit("step", step=state.global_step)
            yield_to_dictation()
    config = MLXTrainingConfig(output_dir=str(directory / "checkpoints"), max_steps=steps,
                               per_device_train_batch_size=1, gradient_accumulation_steps=1,
                               learning_rate=0.0001, warmup_steps=0, save_steps=min(4, steps),
                               save_total_limit=1, logging_steps=1, report_to="none",
                               memory_limit_gb=5, cache_limit_gb=1)
    trainer = MLXDecisionTrainer(network, args=config, train_dataset=items, pad_token_id=pad,
                                 head_learning_rate=0.0001, callbacks=[Progress()])
    trainer.train(resume_from_checkpoint=str(checkpoint) if checkpoint else None)
    out = directory / "adapter"
    decision.save_trainable(network, out)
    weights = out / "trainable.safetensors"
    digest = checksum(weights)
    metadata = dict(recipe=recipe["id"], repo=recipe["repo"], revision=recipe["revision"], folder=recipe["folder"],
                    rank=rank, steps=steps, sha256=digest, bytes=weights.stat().st_size)
    (out / "adapter.json").write_text(json.dumps(metadata))
    emit("export", adapter=metadata)


def main():
    args = argparse.ArgumentParser(description=__doc__)
    args.add_argument("op", choices=["train", "evaluate", "predict"])
    args.add_argument("--directory", type=Path, required=True)
    args.add_argument("--steps", type=int, choices=range(1, 65), default=8)
    args.add_argument("--rank", type=int, choices=[2, 4, 8], default=4)
    args.add_argument("--checkpoint", type=Path)
    args.add_argument("--adapter", action="store_true")
    args.add_argument("--recipe", type=Path, default=RECIPE)
    opts = args.parse_args()
    os.environ["HF_HUB_OFFLINE"] = "1"
    yield_to_dictation()
    recipe = load_recipe(opts.recipe)
    if opts.op == "train":
        train(recipe, opts.directory, opts.steps, opts.rank, checkpoint=opts.checkpoint)
    else:
        pipe = open_pipeline(recipe, opts.directory / "adapter" if opts.adapter else None)
        if opts.op == "evaluate":
            emit("evaluation", metrics=evaluate(pipe, recipe))
        else:
            text = sys.stdin.readline(4097).strip()
            if not text or len(text) > 4000:
                raise ValueError("Enter a short test utterance.")
            emit("prediction", **classify(pipe, recipe["question"], text))


if __name__ == "__main__":
    main()
