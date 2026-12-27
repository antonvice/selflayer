"""Submit a Selflayer job to Studio and collect the result. This client never loads weights."""

import argparse
import base64
import hashlib
import io
import json
import os
from pathlib import Path
import signal
import struct
import sys
import tempfile
import time
import wave

sys.path.insert(0, str(Path(__file__).resolve().parent))
import studio_api as api
from engine_jobs import OUTPUT


def event(kind, **fields):
    print("WHISPERPUNK " + json.dumps(dict(event=kind, **fields)), flush=True)


def save(path, data):
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as file:
        staging = Path(file.name)
        try:
            file.write(data)
            file.flush()
            os.replace(staging, path)
        finally:
            staging.unlink(missing_ok=True)


def remote_status(directory, task):
    ref = directory / "studio-reference.json"
    if ref.is_file():
        saved = json.loads(ref.read_text())
        path = "/v1/fine_tuning/jobs/" if task["kind"] == "llm" else "/v1/videos/"
        return {"id": saved["id"], "route": path + api.path_id(saved["id"])}
    if task["kind"] == "llm":
        training = api.file_upload(directory / "data/train.jsonl")
        validation = api.file_upload(directory / "data/valid.jsonl")
        response = api.request(
            "/v1/fine_tuning/jobs",
            dict(
                model=task.get("studioPath") or task["model"],
                training_file=training,
                validation_file=validation,
                max_steps=task["steps"],
                lora_r=task["rank"],
                max_seq_length=512,
                hyperparameters={"batch_size": 1},
                suffix="whisperpunk-" + directory.name,
                enable_wandb=False,
            ),
            owner=True,
            timeout=120,
        )
        path = "/v1/fine_tuning/jobs/"
    else:
        response = api.request(
            "/v1/videos",
            dict(
                model=task["model"],
                prompt=task["prompt"],
                seconds=str(task["seconds"]),
                size=f"{task['size']}x{task['size']}",
                seed=task["seed"],
            ),
            owner=True,
            timeout=240,
        )
        path = "/v1/videos/"
    item = dict(id=response["id"], route=path + api.path_id(response["id"]))
    save(ref, json.dumps(item).encode())
    return item


def collect(directory, task):
    kind = task["kind"]
    kwargs = dict(owner=True, timeout=1800)
    if kind == "image":
        n = task["size"]
        row = api.request(
            "/v1/images/generations",
            dict(
                model=task["model"],
                prompt=task["prompt"],
                size=f"{n}x{n}",
                seed=task["seed"],
                response_format="b64_json",
            ),
            **kwargs,
        )["data"][0]
        raw = base64.b64decode(row["b64_json"], validate=True)
        if raw[:8] != b"\x89PNG\r\n\x1a\n":
            raise ValueError("Studio did not return a PNG.")
        width, height = struct.unpack(">II", raw[16:24])
        return raw, dict(width=width, height=height)
    if kind == "music":
        row = api.request(
            "/v1/audio/run",
            dict(
                model=task["model"],
                workflow="music",
                mode="song",
                text=task["prompt"],
                lyrics=task["lyrics"],
                duration_s=task["seconds"],
                seed=task["seed"],
                options={"num_inference_steps": 4} if task["seconds"] <= 5 else {},
                cancel_id="whisperpunk-" + directory.name,
            ),
            **kwargs,
        )
        if row.get("audio"):
            raw = base64.b64decode(row["audio"]["data"], validate=True)
        else:
            clip = next((c for c in row["clips"] if c.get("role") == "output"), None)
            if not clip:
                raise ValueError("Studio returned no output clip.")
            raw = api.request(
                "/v1/audio/gallery/" + api.path_id(clip["id"]) + "/file",
                owner=True,
                raw=True,
            )
        with wave.open(io.BytesIO(raw)) as f:
            if f.getnframes() < 1:
                raise ValueError("Studio returned an empty WAV.")
            return raw, dict(
                seconds=f.getnframes() / f.getframerate(),
                sampleRate=f.getframerate(),
                channels=f.getnchannels(),
            )
    remote = remote_status(directory, task)
    route = remote["route"]
    previous = None
    while True:
        value = api.request(route, owner=True)
        state = value["status"]
        if state != previous:
            event("stage", label="Studio · " + state)
            previous = state
        if state in ("failed", "cancelled", "canceled"):
            failure = value.get("error") or {}
            # Terminal jobs can be retried explicitly as fresh Studio jobs.
            (directory / "studio-reference.json").unlink(missing_ok=True)
            raise ValueError(
                str(
                    failure.get("message", state)
                    if isinstance(failure, dict)
                    else failure
                )[:450]
            )
        if state in ("succeeded", "completed"):
            break
        time.sleep(1.5)
    if kind == "llm":
        model = value.get("fine_tuned_model")
        if not model:
            raise ValueError(
                "Studio completed training without reporting the resulting model."
            )
        receipt = dict(id=remote["id"], model=model, base=task["model"], status=state)
        return json.dumps(receipt, indent=2).encode(), dict(
            studioModel=model, **task["examples"]
        )
    raw = api.request(route + "/content", owner=True, raw=True, timeout=120)
    if len(raw) < 12 or raw[4:8] != b"ftyp":
        raise ValueError("Studio did not return an MP4.")
    return raw, {"seconds": float(value["seconds"]) if value.get("seconds") else None}


def cancel(directory, kind):
    ref = directory / "studio-reference.json"
    if kind == "music":
        api.request(
            "/api/inference/audio/cancel",
            {"cancel_id": "whisperpunk-" + directory.name},
            owner=True,
            timeout=3,
        )
    if ref.is_file():
        row = json.loads(ref.read_text())
        path = (
            "/v1/fine_tuning/jobs/" if kind == "llm" else "/v1/videos/"
        ) + api.path_id(row["id"])
        if kind == "llm":
            api.request(path + "/cancel", {}, owner=True, timeout=4)
        elif kind == "video" and api.request(path, owner=True, timeout=3).get(
            "status"
        ) in ("queued", "in_progress"):
            api.request(path, method="DELETE", owner=True, timeout=4)
        ref.unlink(missing_ok=True)


def try_model(directory, text):
    receipt = json.loads((directory / "studio-job.json").read_text())
    job_id = receipt["id"]
    if not job_id.startswith("ftjob_"):
        raise ValueError("Studio returned an unknown training job reference.")
    # Training returns an alias, while the load API expects the saved run directory.
    run = api.request("/api/train/runs/" + api.path_id(job_id[2:]), owner=True)["run"]
    output = run.get("output_dir")
    if (
        not output
        or Path(output).name != receipt["model"]
        or run.get("status") not in ("completed", "succeeded")
    ):
        raise ValueError("Studio could not locate this completed adapter.")
    api.request("/api/inference/load", {"model_path": output}, owner=True, timeout=120)
    result = api.request(
        "/v1/chat/completions",
        {
            "model": receipt["model"],
            "messages": [{"role": "user", "content": text}],
            "max_tokens": 96,
            "stream": False,
            "chat_template_kwargs": {"enable_thinking": False},
        },
        owner=True,
        timeout=150,
    )
    return result["choices"][0]["message"]["content"]


def run(directory):
    task = json.loads((directory / "engine.json").read_text())
    kind = task["kind"]
    start = time.monotonic()
    event("stage", label="Waiting for Unsloth Studio")
    try:
        raw, info = collect(directory, task)
    except InterruptedError:
        cancel(directory, kind)
        raise
    file = OUTPUT[kind]
    save(directory / file, raw)
    receipt = dict(
        **info,
        artifact=file,
        bytes=len(raw),
        sha256=hashlib.sha256(raw).hexdigest(),
        elapsed=round(time.monotonic() - start, 2),
        engine="Unsloth Studio",
    )
    save(directory / "receipt.json", json.dumps(receipt).encode())
    event("step", step=task["steps"])


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("mode", choices=("run", "try"))
    parser.add_argument("directory", type=Path)
    args = parser.parse_args()

    def stop(_sig, _frame):
        raise InterruptedError("Stopped.")

    signal.signal(signal.SIGTERM, stop)
    try:
        if args.mode == "run":
            run(args.directory)
        else:
            event("answer", text=try_model(args.directory, sys.stdin.read()))
    except (OSError, ValueError, RuntimeError, KeyError, IndexError) as exc:
        event("error", message=str(exc)[:500])
        sys.exit(1)
