"""Selflayer input validation and result metadata. Studio owns the model catalog and execution."""

import hashlib
import json
import os
from urllib.parse import urlencode
from pathlib import Path
import studio_api as studio

OUTPUT = {
    "image": "image.png",
    "video": "video.mp4",
    "music": "music.wav",
    "llm": "studio-job.json",
}
EXAMPLES = [
    ("copper", "COPPER"),
    ("lemon", "LEMON"),
    ("plum", "PLUM"),
    ("ocean", "OCEAN"),
    ("lake", "LAKE"),
    ("mint", "MINT"),
]


def options(_python=None):
    rows = studio.request("/v1/models")["data"]
    local = sorted({r["id"] for r in rows if r.get("owned_by") == "unsloth-studio"})
    models = [
        dict(id=m, name=m)
        for m in local
        if "mlx" in m.lower()
        and not any(
            word in m.lower()
            for word in ("audio", "gguf", "embed", "diffusion", "adapter", "tts", "whisper", "asr")
        )
    ]
    names = {"music": studio.MUSIC, "llm": models[0]["id"] if models else ""}
    reasons = {
        "llm": ""
        if models
        else "Select or install a trainable language model in Studio.",
        "music": ""
        if studio.MUSIC in local
        else "Select or install MiniMax Music 3 in Studio.",
    }
    for kind, segment in (("image", "images"), ("video", "video")):
        status = studio.request("/api/inference/" + segment + "/status", owner=True)
        names[kind] = (
            (status.get("display_repo_id") or status.get("repo_id") or "")
            if status.get("loaded")
            else ""
        )
        reasons[kind] = (
            ""
            if names[kind]
            else "Load a compatible " + kind + " model in Unsloth Studio."
        )
    chat_models = [
        m
        for m in local
        if not any(
            word in m.lower()
            for word in (
                "audio-cpp",
                "audiocpp",
                "nemotron",
                "embed",
                "motion",
                "mmproj",
                "whisper",
                "sdxl",
                "diffusion",
                "music",
            )
        )
    ]
    return {
        "llms": models,
        "models": names,
        "reasons": reasons,
        "catalog": local,
        "chatModels": chat_models,
    }


def training_source(model):
    # Studio publishes bare display IDs for imported local folders. The training
    # endpoint expects their actual path; sending the display ID triggers a Hub lookup.
    if "/" in model:
        info = studio.request(
            "/api/models/cached-model-path?" + urlencode({"repo_id": model}), owner=True
        )
        path = Path(info.get("path", ""))
    else:
        rows = studio.request("/api/models/local", owner=True)["models"]
        row = next(
            (
                r
                for r in rows
                if Path(r.get("path", "")).name == model and not r.get("partial")
            ),
            None,
        )
        path = Path(row["path"]) if row else Path()
    if (
        not path.is_absolute()
        or not (path / "config.json").is_file()
        or not any(path.glob("*.safetensors"))
    ):
        raise ValueError(
            "Studio could not resolve complete local training weights for this model."
        )
    return str(path)


def integer(value, name, lo, hi):
    if type(value) is not int or not lo <= value <= hi:
        raise ValueError(f"{name} must be between {lo} and {hi}.")
    return value


def prepare(spec, python=None):
    if not isinstance(spec, dict) or spec.get("kind") not in OUTPUT:
        raise ValueError("Choose an Engine task.")
    kind = spec["kind"]
    info = options(python)
    if info["reasons"][kind]:
        raise ValueError(info["reasons"][kind])
    if kind == "llm":
        if spec.get("model") not in {m["id"] for m in info["llms"]}:
            raise ValueError("Choose a Studio language model.")
        rank = spec.get("rank", 4)
        if type(rank) is not int or rank not in (2, 4, 8, 16):
            raise ValueError("Choose a listed LoRA rank.")
        return dict(
            kind=kind,
            model=spec["model"],
            studioPath=training_source(spec["model"]),
            steps=integer(spec.get("steps", 4), "Steps", 1, 2000),
            rank=rank,
        )
    prompt = spec.get("prompt")
    if not isinstance(prompt, str) or not 0 < len(prompt.strip()) <= 4000:
        raise ValueError("Enter a short prompt.")
    seed = spec.get("seed")
    task = dict(
        kind=kind,
        model=info["models"][kind],
        prompt=prompt.strip(),
        seed=integer(
            int.from_bytes(os.urandom(4), "big") if seed is None else seed,
            "Seed",
            0,
            2**32 - 1,
        ),
        steps=1,
    )
    if kind == "music":
        lyrics = spec.get("lyrics", "")
        if not isinstance(lyrics, str) or not 0 < len(lyrics.strip()) <= 2000:
            raise ValueError("MiniMax Music 3 needs lyrics. Enter a verse.")
        task.update(
            seconds=max(5, integer(spec.get("seconds", 5), "Seconds", 2, 30)),
            lyrics=lyrics.strip(),
        )
    else:
        size = spec.get("size", 512)
        if type(size) is not int or size not in (256, 384, 512):
            raise ValueError("Choose a listed resolution.")
        task["size"] = size
        if kind == "video":
            task["seconds"] = integer(spec.get("seconds", 2), "Seconds", 1, 8)
    return task


def example_data():
    return [
        dict(
            messages=[
                dict(role="user", content="Write in uppercase: " + a),
                dict(role="assistant", content=b),
            ]
        )
        for a, b in EXAMPLES
    ]


def receipt(directory, kind):
    result = json.loads((directory / "receipt.json").read_text())
    if result.get("artifact") != OUTPUT[kind]:
        raise ValueError("This output belongs to an earlier engine.")
    file = directory / OUTPUT[kind]
    if (
        not file.is_file()
        or not file.stat().st_size
        or file.stat().st_size != result.get("bytes")
    ):
        raise ValueError("The saved output is missing or incomplete.")
    if hashlib.sha256(file.read_bytes()).hexdigest() != result.get("sha256"):
        raise ValueError("The saved output failed its checksum.")
    return result


def normalized(example):
    if not isinstance(example, dict):
        raise ValueError("Expected a JSON object.")
    if set(example) >= {"prompt", "completion"}:
        example = {
            "messages": [
                {"role": "user", "content": example["prompt"]},
                {"role": "assistant", "content": example["completion"]},
            ]
        }
    messages = example.get("messages")
    if not isinstance(messages, list) or not messages or len(messages) > 128:
        raise ValueError("Expected chat messages or a prompt and completion.")
    rows = []
    for entry in messages:
        if (
            not isinstance(entry, dict)
            or entry.get("role") not in ("system", "user", "assistant")
            or not isinstance(entry.get("content"), str)
            or not entry["content"].strip()
        ):
            raise ValueError("Each message needs a role and nonempty text.")
        rows.append({"role": entry["role"], "content": entry["content"]})
    if rows[-1]["role"] != "assistant" or not any(r["role"] == "user" for r in rows):
        raise ValueError("The last message must be an assistant answer to a user.")
    return {"messages": rows}


def dataset(directory, source):
    if source:
        path = Path(source)
        if path.suffix.lower() != ".jsonl" or not path.is_file():
            raise ValueError("Choose a regular .jsonl training file.")
        if path.stat().st_size > 256 * 1024 * 1024:
            raise ValueError("Choose a JSONL file under 256 MiB.")
        from contextlib import closing

        stream = closing(path.open(encoding="utf-8-sig"))
    else:
        from contextlib import nullcontext

        stream = nullcontext(map(json.dumps, example_data()))
    out = directory / "data"
    out.mkdir()
    seen = set()
    by_prompt = {}
    counts = {"train": 0, "valid": 0}
    with (
        stream as lines,
        (out / "train.jsonl").open("w") as train,
        (out / "valid.jsonl").open("w") as valid,
    ):
        for n, line in enumerate(lines, 1):
            if not line.strip():
                continue
            if len(line) > 512 * 1024:
                raise ValueError(f"Row {n} exceeds 512 KiB.")
            try:
                example = normalized(json.loads(line))
                text = json.dumps(example, ensure_ascii=False, sort_keys=True)
            except ValueError as e:
                raise ValueError(f"Row {n}: {e}") from e
            key = hashlib.sha256(text.encode()).digest()
            if key in seen:
                continue
            seen.add(key)
            prompt = hashlib.sha256(
                json.dumps(example["messages"][:-1], sort_keys=True).encode()
            ).digest()
            if prompt not in by_prompt:
                by_prompt[prompt] = "valid" if len(by_prompt) % 10 == 1 else "train"
            split = by_prompt[prompt]
            (valid if split == "valid" else train).write(text + "\n")
            counts[split] += 1
    if not all(counts.values()):
        raise ValueError("Use at least two distinct training prompts with answers.")
    return counts
