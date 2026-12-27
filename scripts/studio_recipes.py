"""Project Studio's installed learning recipes and saved graphs into the compact editor."""
import json
import re
from pathlib import Path
import time
import uuid

import studio_api as studio
from studio_training import api, datasets, integer, select

ROOT = "/api/data-recipe"
TEMPLATES = {
    "instruction-from-answer": ("Instruction from Answer", "Generate instructions from seed answers."),
    "pdf-grounded-qa": ("PDF Document QA", "Turn document passages into grounded questions and answers."),
    "ocr-document-extraction": ("OCR Document Extraction", "Extract training examples from images."),
    "text-to-python": ("Text to Python", "Generate and evaluate instruction-to-code pairs."),
    "text-to-sql": ("Text to SQL", "Build questions and schema-aware SQL answers."),
    "structured-outputs-jinja": ("Structured Outputs + Jinja", "Project structured answers into named fields."),
    "github-support-bot": ("GitHub Crawler", "Build examples from repository activity."),
    "books-and-documents": ("Books & Documents to Text", "Extract training text from a local document."),
}


def installed_templates():
    lib = Path.home() / ".unsloth/studio/unsloth_studio/lib"
    # Studio ships a content-hashed JSON export for each gallery card.
    assets = sorted(lib.glob("python*/site-packages/studio/frontend/dist/assets"))
    if not assets:
        return {}
    directory = max(assets, key=lambda p: p.stat().st_mtime)
    result = {}
    for key in TEMPLATES:
        matches = list(directory.glob(key + "-*.json"))
        if matches:
            result[key] = max(matches, key=lambda p: p.stat().st_mtime)
    return result


def library():
    saved = api(ROOT + "/recipes")["recipes"]
    return dict(saved=[dict(id=r["id"], name=r["name"], updated=r["updatedAt"]) for r in saved],
                templates=[dict(id=k, name=TEMPLATES[k][0], description=TEMPLATES[k][1]) for k in installed_templates()])


def load(ref):
    if ref.get("type") == "template":
        key = ref.get("id")
        path = installed_templates().get(key)
        if not path:
            raise ValueError("This learning recipe is unavailable in the installed Studio.")
        return dict(name=TEMPLATES[key][0], payload=json.loads(path.read_text()), learningRecipeId=key,
                    learningRecipeTitle=TEMPLATES[key][0])
    if ref.get("type") == "saved":
        return api(ROOT + "/recipes/" + studio.path_id(ref["id"]))
    raise ValueError("Choose a Studio recipe.")


def describe(record):
    payload = record["payload"]
    graph = payload["recipe"]
    source = (graph.get("seed_config") or {}).get("source") or {}
    blocks = []
    for c in graph.get("columns", []):
        field = next((f for f in ("prompt", "expr") if isinstance(c.get(f), str)), None)
        blocks.append(dict(name=c["name"], kind=c.get("column_type", "column"), field=field,
                           text=c[field] if field else "", output=not c.get("drop", False)))
    providers = graph.get("model_providers") or []
    ready = all(p.get("is_local") or p.get("endpoint") for p in providers)
    return dict(name=record["name"], version=record.get("updatedAt"), seed=source.get("seed_type"),
                file=(payload.get("ui") or {}).get("unstructured_file_name") or "",
                rows=(payload.get("run") or {}).get("rows", 5), blocks=blocks,
                seedValue=", ".join(source.get("repos", [])) if source.get("seed_type") == "github_repo" else source.get("path", ""),
                models=[c.get("model") or "" for c in graph.get("model_configs", [])],
                providers=[p["name"] for p in providers], configured=ready,
                edges=[dict(source=e["from"], target=e["to"]) for e in (payload.get("ui") or {}).get("edges", [])
                       if e.get("from") and e.get("to")])


def apply_changes(record, req):
    if "updatedAt" in record and req.get("version") != record["updatedAt"]:
        raise ValueError("This recipe changed in Studio. Reopen it before applying your edits.")
    payload = record["payload"]
    graph = payload["recipe"]
    name = req.get("name", record["name"])
    if not isinstance(name, str) or not 0 < len(name.strip()) <= 160:
        raise ValueError("Give the recipe a short name.")
    record["name"] = name.strip()
    rows = integer(req.get("rows", 5), "Rows", 1, 100000)
    payload.setdefault("run", {})["rows"] = rows
    for key, value in req.get("edits", {}).items():
        column = select(graph["columns"], "name", key, "recipe block")
        field = next((f for f in ("prompt", "expr") if isinstance(column.get(f), str)), None)
        if not field or not isinstance(value, str) or not 0 < len(value.strip()) <= 24000:
            raise ValueError("Enter a prompt or expression for the selected block.")
        column[field] = value
    # A blank model preserves the saved provider configuration. A local choice explicitly replaces it.
    local = req.get("localModel")
    if local:
        from model_hub import inventory
        if local not in {r["chatId"] for r in inventory()["rows"] if r.get("chatId")}:
            raise ValueError("Choose an installed Studio chat model.")
        for p in graph.get("model_providers", []):
            provider_name = p["name"]
            p.clear()
            p.update(name=provider_name, provider_type="openai", is_local=True, endpoint="")
        for m in graph.get("model_configs", []):
            m.update(model=local)
            m.pop("gguf_variant", None)
    updated_seed = req.get("seedValue")
    if updated_seed is not None:
        source = (graph.get("seed_config") or {}).get("source") or {}
        repos = [v.strip() for v in updated_seed.split(",")] if isinstance(updated_seed, str) else []
        if not 0 < len(repos) <= 20 or not all(re.fullmatch(r"[\w.-]+/[\w.-]+", v) and ".." not in v for v in repos):
            raise ValueError("Enter a repository as owner/name.")
        if source.get("seed_type") == "github_repo":
            source["repos"] = repos
        elif source.get("seed_type") == "hf" and len(repos) == 1:
            source["path"] = repos[0]
        else:
            raise ValueError("This source does not accept a repository here.")
    doc = req.get("document")
    if doc:
        source = ((graph.get("seed_config") or {}).get("source") or {})
        if source.get("seed_type") != "unstructured":
            raise ValueError("Choose a recipe that accepts documents.")
        block, file = (uuid.UUID(doc[k]).hex for k in ("block", "file"))
        info = api(ROOT + "/seed/inspect-upload", dict(block_id=block, file_ids=[file],
                   file_names=[doc["name"]], seed_source_type="unstructured", preview_size=1,
                   unstructured_chunk_size=source.get("chunk_size"), unstructured_chunk_overlap=source.get("chunk_overlap")))
        source.pop("path", None)
        source["paths"] = info["resolved_paths"]
        payload.setdefault("ui", {}).update(unstructured_file_name=doc["name"], seed_columns=info["columns"])
    return record


def save(record, req):
    stamp = int(time.time() * 1000)
    if "id" in record:
        record["baseUpdatedAt"] = record["updatedAt"]
        stamp = max(stamp, record["updatedAt"] + 1)
    else:
        record.update(id=str(uuid.UUID(req["newId"])), createdAt=stamp)
    record["updatedAt"] = stamp
    api(ROOT + "/recipes/" + studio.path_id(record["id"]), record, method="PUT")
    return dict(id=record["id"], version=stamp)


def executions(recipe_id):
    return api(ROOT + "/recipes/" + studio.path_id(recipe_id) + "/executions")["executions"]


def write_execution(r):
    path = ROOT + "/recipes/" + studio.path_id(r["recipeId"]) + "/executions/" + studio.path_id(r["id"])
    api(path, r, method="PUT", raw=True)


def start_execution_record(record, job_id, run):
    if "id" not in record:
        return
    write_execution(dict(id=job_id, jobId=job_id, recipeId=record["id"], kind=run["execution_type"],
                         run_name=record["name"], status="pending", rows=run["rows"], createdAt=int(time.time()*1000),
                         finishedAt=None, recipeSignature="", stage="pending", current_column=None, completed_columns=[],
                         progress=None, column_progress=None, batch=None, source_progress=None, model_usage=None,
                         lastEventId=None, artifact_path=None, log_lines=[], dataset=[], datasetTotal=0, datasetPage=1,
                         datasetPageSize=20, analysis=None, processor_artifacts=None, error=None))


def finish_execution(recipe_id, info, samples):
    for record in executions(recipe_id):
        if record.get("jobId") != info["job_id"] or record.get("status") in ("completed", "error", "cancelled"):
            continue
        for key in ("status", "stage", "progress", "artifact_path", "error", "current_column", "completed_columns"):
            record[key] = info.get(key)
        record.update(finishedAt=int((info.get("finished_at") or time.time()) * 1000))
        if samples is None and info["status"] == "completed" and info.get("execution_type") == "preview":
            samples = api(ROOT + "/jobs/" + studio.path_id(info["job_id"]) + "/dataset?limit=5")
        if samples is not None:
            record.update(dataset=samples["dataset"], datasetTotal=samples["total"])
        write_execution(record)
        break


def use_local_model(model):
    served = select(api("/v1/models")["data"], "id", model, "cached recipe model")
    if not served.get("loaded"):
        args = dict(model_path=model, use_saved_settings=True, alongside=True)
        if served.get("quant") and "gguf" in model.lower():
            args["gguf_variant"] = served["quant"]
        result = api("/api/inference/load", args, timeout=120)
        if result.get("status") not in ("loaded", "already_loaded"):
            raise ValueError("Studio could not load the selected recipe model.")


def execute(req):
    record = apply_changes(load(req["ref"]), req)
    action = req.get("action")
    if action == "save":
        return save(record, req)
    if action not in ("check", "preview", "full"):
        raise ValueError("Choose Check, Preview, or Build.")
    payload = record["payload"]
    checked = api(ROOT + "/validate", {"recipe": payload["recipe"]}, timeout=90)
    if not checked.get("valid"):
        raise ValueError(" · ".join(str(e.get("message", "Invalid block")) for e in checked.get("errors", [])[:4])
                         or "Studio could not validate the recipe.")
    if action == "check":
        return {"valid": True}
    run = dict(payload.get("run") or {}, execution_type=action, preview=action=="preview", run_name=record["name"])
    if action == "preview":
        run["rows"] = min(5, run["rows"])
    graph = payload["recipe"]
    providers = {p["name"] for p in graph.get("model_providers", []) if p.get("is_local")}
    used = {c.get("model_alias") for c in graph.get("columns", [])}
    selected = {m["model"] for m in graph.get("model_configs", [])
                if m.get("provider") in providers and m.get("alias") in used and m.get("model") not in (None, "", "local")}
    if len(selected) == 1:
        use_local_model(selected.pop())
    response = api(ROOT + "/jobs", dict(recipe=payload["recipe"], run=run), timeout=120)
    result = {"id": response["job_id"], "recipeId": record.get("id")}
    try:
        start_execution_record(record, result["id"], run)
    except studio.StudioError:
        result["warning"] = "Running in Studio. Its recipe history entry could not be saved."
    return result


def job(req):
    current = not req.get("id")
    route = "/jobs/current" if current else "/jobs/" + studio.path_id(req["id"]) + "/status"
    try:
        info = api(ROOT + route)
    except studio.StudioError as e:
        if current and str(e).startswith("Studio 404:"):
            return {"job": None}
        raise
    out = {k: info.get(k) for k in ("job_id", "status", "execution_type", "stage", "error", "progress")}
    rows = None
    if out["status"] == "completed":
        if info.get("artifact_path") and out["execution_type"] == "full":
            directory = Path(info["artifact_path"])
            out["dataset"] = next((r["id"] for r in datasets() if r["source"]=="recipe" and
                                   Path(r["path"]) in (directory, directory / "parquet-files")), None)
        if req.get("samples"):
            rows = api(ROOT + "/jobs/" + studio.path_id(out["job_id"]) + "/dataset?limit=3")
            out["samples"] = [{str(k)[:80]: str(v)[:600] for k,v in list(row.items())[:8]} for row in rows["dataset"]]
    if req.get("recipeId") and out["status"] in ("completed","cancelled","error"):
        finish_execution(req["recipeId"], info, rows)
    return {"job": out}


def dispatch(req):
    op = req.get("op")
    if op == "recipes": return library()
    if op == "recipe":
        graph = describe(load(req["ref"]))
        if req["ref"].get("type") == "saved":
            graph["runs"] = [{k: r.get(k) for k in ("jobId","kind","status","rows")} for r in executions(req["ref"]["id"])[:10]]
        if graph["providers"]:
            from model_hub import inventory
            graph["localModels"] = [r["chatId"] for r in inventory()["rows"] if r.get("chatId")]
        return graph
    if op == "apply": return execute(req)
    if op == "recipejob": return job(req)
    if op == "cancelrecipe": return api(ROOT + "/jobs/" + studio.path_id(req["id"]) + "/cancel", {})
    raise ValueError("Unknown Train action.")
