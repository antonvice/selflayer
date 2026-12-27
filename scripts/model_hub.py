"""Selflayer's model picker. Studio owns transfers, cache layout, and inference."""
import json
import re
import shutil
from pathlib import Path
from urllib.parse import quote, urlencode
from urllib.request import Request, urlopen
from urllib.error import HTTPError, URLError

import studio_api as studio

PART = r"[A-Za-z0-9][A-Za-z0-9._-]{0,95}"
REPO = re.compile(fr"{PART}(?:/{PART})?")
QUANT = re.compile(r"[A-Za-z0-9][A-Za-z0-9._+-]{0,95}")
CHAT_TASKS = {"text-generation", "image-text-to-text", "any-to-any", "conversational", "text2text-generation"}
SPECIALIST = re.compile(r"(?:^|[/_.-])(?:tts|asr|audio|music|whisper|flux|diffusion|embed(?:ding)?s?|vocoder|kokoro|seedvc|glide|sdxl|reranker)(?:$|[/_.-])", re.I)


def hub(route, params=None, body=None):
    path = "/api/hub/" + route
    if params:
        path += "?" + urlencode(params)
    return studio.request(path, body, owner=True, timeout=40)


def free_disk():
    try:
        path = Path(hub("models-folder")["path"])
    except (OSError, KeyError, studio.StudioError):
        return None
    if not path.is_absolute():
        return None
    for directory in (path, *path.parents):
        if directory.is_dir():
            return shutil.disk_usage(directory).free
    return None


def inventory(include_disk=True):
    served = {r["id"]: r for r in studio.request("/v1/models")["data"]
              if r.get("owned_by") == "unsloth-studio"}
    models = {}
    for row in hub("local")["models"]:
        key = row.get("model_id") or row.get("repo_id") or row.get("display_name")
        if not key:
            continue
        load_id = row.get("load_id")
        if load_id not in served and key in served:
            load_id = key
        task = row.get("task")
        can_chat = (load_id in served and row.get("capabilities", {}).get("can_chat") and
                    not row.get("partial") and (not task or task in CHAT_TASKS) and not SPECIALIST.search(key))
        item = dict(id=key, format=row.get("model_format", "unknown"), task=task, bytes=row.get("size_bytes"),
                    chatId=load_id if can_chat else None, partial=bool(row.get("partial")),
                    quant=served.get(load_id, {}).get("quant"), loaded=bool(served.get(load_id, {}).get("loaded")))
        if key not in models or (models[key]["partial"] and not item["partial"]) or (can_chat and not models[key]["chatId"]):
            models[key] = item
    return {"rows": sorted(models.values(), key=lambda r: r["id"].casefold()), "freeDisk": free_disk() if include_disk else None}


def flat_snapshot(repo, fmt):
    # Studio's folder variants take precedence. Only offer whole-snapshot transfers
    # for a single, identifiable checkpoint. A mixed repository can be enormous.
    url = "https://huggingface.co/api/models/" + quote(repo, safe="/") + "?blobs=true"
    try:
        with urlopen(Request(url, headers={"User-Agent": "Selflayer-Model-Hub"}), timeout=14) as response:
            meta = json.load(response)
    except (HTTPError, URLError, TimeoutError, ValueError) as exc:
        raise ValueError("Hugging Face could not confirm this checkpoint.") from exc
    if fmt == "mlx" and meta.get("library_name") != "mlx" and "mlx" not in meta.get("tags", []):
        return None
    # Studio's standard snapshot plan omits ONNX and OpenVINO exports. Include
    # remaining config/tokenizer files in the transfer, only tensors in RAM.
    files = {f["rfilename"]: f.get("size") for f in meta.get("siblings", [])
             if not f["rfilename"].startswith(("onnx/", "openvino/")) and not f["rfilename"].endswith(".onnx")}
    weights = [name for name in files if name.endswith(".safetensors")]
    if not weights or "config.json" not in files or any("/" in w for w in weights):
        return None
    # Multiple unrelated root weights can be distinct checkpoints. A numbered,
    # complete set sharing one stem is the usual sharded safetensors layout.
    if len(weights) > 1:
        shards = [re.fullmatch(r"(.+)-(\d+)-of-(\d+)\.safetensors", name) for name in weights]
        if not all(shards) or len({(s[1], s[3]) for s in shards}) != 1:
            return None
        if int(shards[0][3]) != len(shards) or {int(s[2]) for s in shards} != set(range(1, len(shards)+1)):
            return None
    if any(name.lower().endswith((".gguf", ".bin", ".pt", ".pth", ".npz")) and name != "training_args.bin" for name in files):
        return None
    if any(type(size) is not int or size < 0 for size in files.values()):
        return None
    size = sum(files[w] for w in weights)
    if size <= 0:
        return None
    match = re.search(r"(?:^|[-_])(\d+(?:\.\d+)?[-_]?bits?|bf16|fp16|mxfp4)(?:$|[-_])", repo, re.I)
    label = "MLX checkpoint" if fmt == "mlx" else "Base checkpoint"
    return dict(quant="", label=match[1] if match else label, bytes=size,
                download=sum(files.values()), installed=False, partial=False, lookup=0)


def variants(repo, fmt, offline=False):
    data = hub("gguf-variants", {"repo_id": repo, "offline": str(offline).lower()})
    rows = []
    for v in data["variants"]:
        quant = v.get("quant", "")
        if not QUANT.fullmatch(quant) or v.get("cleanable"):
            continue
        rows.append(dict(quant=quant, label=v.get("display_label") or quant, bytes=v.get("size_bytes"),
                         download=v.get("download_size_bytes") or v.get("size_bytes"),
                         remaining=v.get("download_remaining_bytes"), lookup=v.get("lookup_table_bytes", 0),
                         installed=bool(v.get("downloaded")), partial=bool(v.get("partial")),
                         residentGiB=v.get("estimated_resident_gb")))
    if not rows and fmt in ("mlx", "safetensors") and not offline:
        row = flat_snapshot(repo, fmt)
        if row:
            row["installed"] = bool(hub("download-progress", {"repo_id": repo, "expected_bytes": row["download"]}).get("complete_on_disk"))
            rows.append(row)
    return {"variants": rows, "vision": bool(data.get("has_vision")), "preferred": data.get("default_variant"),
            "dependenciesKnown": bool(data.get("dependencies_resolved"))}


def selectable(model):
    base, sep, quant = model.partition(":")
    if not REPO.fullmatch(base) or ".." in base or (sep and not QUANT.fullmatch(quant)):
        raise ValueError("Choose an installed Studio chat model.")
    if base not in {r["chatId"] for r in inventory()["rows"]}:
        raise ValueError("Studio has no installed chat model with this name.")
    if sep:
        info = studio.request("/v1/models/" + quote(model, safe="/:"))
        if info.get("id", "").casefold() != model.casefold():
            raise ValueError("Studio could not resolve that installed quantization.")
    return True


def dispatch(cmd):
    op = cmd["op"]
    if op == "inventory":
        return inventory()
    if op == "selectable":
        return selectable(cmd["model"])
    repo = cmd.get("repo", "")
    fmt = cmd.get("format", "gguf")
    quant = cmd.get("quant", "")
    if not REPO.fullmatch(repo) or ".." in repo or fmt not in ("gguf", "mlx", "safetensors") or (quant and not QUANT.fullmatch(quant)):
        raise ValueError("Choose a Hugging Face model and a listed quantization.")
    if op == "variants":
        return variants(repo, fmt, cmd.get("offline") is True)
    if op == "download":
        plan = variants(repo, fmt)
        row = next((v for v in plan["variants"] if v["quant"] == quant), None)
        if not row or not row["download"]:
            raise ValueError("Studio could not verify this download. Refresh the quantizations.")
        if row["installed"]:
            return {"state": "complete", "verified": True}
        if cmd.get("bytes") is not None and row["download"] != cmd["bytes"]:
            raise ValueError("The package size changed. Refresh its quantizations before downloading.")
        space = free_disk()
        remaining = row.get("remaining")
        if space is not None and (row["download"] if remaining is None else remaining) > space:
            raise ValueError("There is too little space in Studio’s model folder.")
        body = {"repo_id": repo, "transport_mode": "auto"}
        if quant:
            body["gguf_variant"] = quant
        return hub("download", body=body)
    key = {"repo_id": repo, "gguf_variant": quant}
    if op == "transfer":
        status = hub("download-status", key)
        if status["state"] not in ("error", "cancelled"):
            size = cmd.get("bytes", 0)
            if type(size) is not int or not 0 <= size < 2**60:
                raise ValueError("Invalid transfer size.")
            target = {"repo_id": repo, "expected_bytes": size}
            if quant:
                target["variant"] = quant
            progress = hub("gguf-download-progress" if quant else "download-progress", target)
            status.update(received=progress["downloaded_bytes"], total=progress["expected_bytes"],
                          verified=bool(progress.get("complete_on_disk")))
        return status
    if op == "cancel" and type(cmd.get("generation")) is int and cmd["generation"] > 0:
        return hub("download/cancel", body={**key, "generation": cmd["generation"]})
    raise ValueError("Unknown model hub operation.")
