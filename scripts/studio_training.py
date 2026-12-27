"""Train widget operations against the installed Unsloth Studio, using its own catalog and runs."""
import json
import math
from pathlib import Path
import re
import uuid

from engine_jobs import integer
from model_hub import hub, SPECIALIST
import studio_api as studio


HUB_ID = re.compile(r"[\w][\w.-]*(?:/[\w][\w.-]*)?")
ACTIVE = {"loading_model", "loading_dataset", "configuring", "training", "training_drafter", "finalizing"}


def api(path, body=None, **kwargs):
    return studio.request(path, body, owner=True, **kwargs)


def select(rows, key, value, label):
    for row in rows:
        if row.get(key) == value:
            return row
    raise ValueError(f"Refresh and choose a {label} from Studio.")


def full_precision(path):
    # Full tuning updates every weight and cannot train an already quantized MLX checkpoint.
    if not path:
        return False
    try:
        cfg = json.loads((Path(path) / "config.json").read_text())
        return bool(cfg.get("model_type")) and not (cfg.get("quantization") or cfg.get("quantization_config"))
    except (OSError, ValueError):
        return False


def model_list():
    models = []
    for row in hub("local")["models"]:
        caps = row.get("capabilities") or {}
        name = row.get("model_id") or row.get("display_name") or ""
        if (name.casefold().split("/")[-1] != "laya" and not row.get("partial") and caps.get("can_train") and caps.get("can_chat")
                and caps.get("supports_lora") and not SPECIALIST.search(name)
                and row.get("artifact_kind") != "adapter"):
            models.append(dict(id=row["id"], name=name, kind="language",
                               source="On device", path=row.get("path"), format=row.get("model_format"),
                               full=full_precision(row.get("path"))))
    models.sort(key=lambda item: item["name"].casefold())
    return models


def datasets():
    return hub("datasets/local")["datasets"]


def public_sets(rows):
    return [{k: r.get(k) for k in ("id", "label", "rows", "source")} for r in rows]


def catalog():
    hardware = api("/api/train/hardware")
    return dict(models=[{k: r[k] for k in ("id", "name", "kind", "source", "full")} for r in model_list()],
                datasets=public_sets(datasets()), backend=hardware.get("backend"),
                memory=hardware.get("vram_total_gb"))


def dataset_source(spec):
    if spec.get("source") == "hub":
        repo = spec.get("dataset") or ""
        if not HUB_ID.fullmatch(repo) or ".." in repo or len(repo)>180:
            raise ValueError("Enter a Hugging Face dataset ID, such as owner/dataset.")
        return dict(hf_dataset=repo, subset=spec.get("subset") or None, train_split=spec.get("split") or "train")
    elif spec.get("source") == "local":
        chosen = select(datasets(), "id", spec.get("dataset"), "dataset")
        return {"local_datasets": [chosen["path"]]}
    else:
        raise ValueError("Choose a training dataset.")


def inspect_source(source):
    if "local_datasets" in source:
        path = source["local_datasets"][0]
        query = {"dataset_name": path, "local_path": path}
    else:
        query = {"dataset_name": source["hf_dataset"], "subset": source["subset"], "train_split": source["train_split"]}
    data = api("/api/hub/datasets/check-format", query, timeout=60)
    cols = data.get("columns") or []
    keys = set(cols)
    fmt = data.get("detected_format") or "unknown"
    mapping = data.get("suggested_mapping")
    if "text" in keys and keys <= {"text", "source_file", "source", "id"}:
        # Studio's book recipe includes provenance. The MLX trainer needs explicit raw mode.
        ready, fmt, mapping, hint = True, "raw", None, "Plain text"
    else:
        if not mapping:
            for pair in (("prompt", "completion"), ("question", "answer")):
                if set(pair) <= keys:
                    mapping = {pair[0]: "user", pair[1]: "assistant"}
                    break
        ready = bool(cols) and (not data.get("requires_manual_mapping", True) or bool(mapping))
        hint = (fmt.replace("_", " ").capitalize() if fmt != "unknown" else "Mapped columns") if ready else "Choose the input and answer columns."
    return dict(format=fmt if fmt != "unknown" else "auto", ready=ready, columns=cols, mapping=mapping,
                hint=hint, rows=data.get("total_rows"))


def start(spec):
    model = select(model_list(), "id", spec.get("model"), "base model")
    method = spec.get("method", "lora")
    if method not in ("lora", "full") or (method == "full" and not model.get("full")):
        raise ValueError("Full fine-tuning requires an unquantized training checkpoint.")
    limit = spec.get("length")
    if limit not in ("steps", "epochs"):
        raise ValueError("Choose steps or epochs.")
    count = integer(spec.get("count"), limit.capitalize(), 1, 10000 if limit == "steps" else 100)
    rank = integer(spec.get("rank"), "LoRA rank", 1, 256)
    rate = spec.get("rate")
    if type(rate) not in (int, float) or not math.isfinite(rate) or not 0 < rate <= 1:
        raise ValueError("Choose a learning rate above zero and at most one.")
    request_id = str(uuid.UUID(spec.get("requestId") or ""))
    body = dict(start_request_id=request_id, model_name=model["id"],
                training_type="Full Finetuning" if method=="full" else "LoRA/QLoRA", use_lora=method=="lora",
                is_decision=False, load_in_4bit=False, format_type="auto",
                num_epochs=0 if limit == "steps" else count, max_steps=count if limit == "steps" else 0,
                batch_size=integer(spec.get("batch"), "Batch", 1, 64), lora_r=rank, lora_alpha=rank*2,
                gradient_accumulation_steps=integer(spec.get("accumulation"), "Accumulation", 1, 128),
                learning_rate=str(rate), max_seq_length=integer(spec.get("context"), "Context", 64, 32768))
    body.update(model_known_cached=True, model_local_path=model["path"], model_format=model["format"])
    name = spec.get("name") or ""
    if not isinstance(name, str) or len(name) > 80:
        raise ValueError("Use a run name of up to 80 characters.")
    if name.strip():
        body["project_name"] = name.strip()
    source = dataset_source(spec)
    check = inspect_source(source)
    body.update(source, format_type=check["format"])
    if not check["ready"]:
        user, answer = spec.get("userColumn"), spec.get("answerColumn")
        if user == answer or not {user, answer}.issubset(set(check["columns"])):
            raise ValueError(check["hint"])
        body["custom_format_mapping"] = {user: "user", answer: "assistant"}
    elif check.get("mapping"):
        body["custom_format_mapping"] = check["mapping"]
    try:
        response = api("/api/train/start", body, timeout=150)
    except studio.StudioError as error:
        if "unavailable" not in str(error):
            raise
        # The server can accept a request before the client connection drops.
        try:
            record = api("/api/train/start-requests/" + request_id, timeout=8)
        except studio.StudioError:
            raise error
        if record.get("state") in ("pending","accepted") and record.get("job_id"):
            return {"id":record["job_id"], "state":record["state"]}
        raise ValueError(record.get("error") or record.get("message") or str(error)) from None
    if response.get("status") == "error" or not response.get("job_id"):
        raise ValueError(response.get("message") or response.get("error") or "Studio did not start the run.")
    return {"id": response["job_id"], "state": response.get("status")}


def run_state():
    s = api("/api/train/status")
    details = s.get("details") or {}
    history = s.get("metric_history") or {}
    return dict(id=s.get("job_id"), phase=s.get("phase"), active=bool(s.get("is_training_running") or s.get("phase") in ACTIVE),
                message=s.get("error") or s.get("message"), step=details.get("step", (history.get("steps") or [None])[-1]),
                total=details.get("total_steps"), loss=details.get("loss", (history.get("loss") or [None])[-1]))


def history():
    response = api("/api/train/runs?limit=50")
    fields = ("id", "display_name", "project_name", "model_name", "dataset_name", "status", "started_at",
              "final_step", "total_steps", "final_loss", "duration_seconds", "artifacts_available", "error_message")
    return {"runs": [{k: r.get(k) for k in fields} for r in response["runs"]], "total": response["total"]}


def upload(path, document=False):
    path = Path(path)
    if not path.is_file() or not path.stat().st_size:
        raise ValueError("Choose a nonempty file.")
    block = uuid.uuid4().hex
    route = "/api/data-recipe/seed/upload-unstructured-file" if document else "/api/hub/datasets/upload"
    result = studio.multipart_upload(route, path, {"block_id": block} if document else {})
    if document:
        if result.get("status") != "ok":
            raise ValueError(result.get("error") or "Studio could not read the document.")
        return dict(block=block, file=result["file_id"], name=result["filename"])
    chosen = select(datasets(), "path", result["stored_path"], "newly imported dataset")
    return public_sets([chosen])[0]


def dispatch(req):
    op = req.get("op")
    if op == "catalog": return catalog()
    if op == "datasets": return {"datasets": public_sets(datasets())}
    if op == "inspect": return inspect_source(dataset_source(req["spec"]))
    if op == "start": return start(req["spec"])
    if op == "current": return run_state()
    if op == "history": return history()
    if op == "stop":
        return api("/api/train/stop", {"expected_job_id": studio.path_id(req["id"]), "save": True})
    if op in ("upload", "document"):
        return upload(req["pickedFile"], document=op == "document")
    import studio_recipes
    return studio_recipes.dispatch(req)
