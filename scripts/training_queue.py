"""Local, single-worker queue for the Train widget. Opening Train only reads metadata."""
import argparse
from contextlib import closing
import fcntl
import json
import os
from pathlib import Path
import signal
import sqlite3
import subprocess
import sys
import time
import tempfile

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))  # Packaged helpers also run with isolated Python.
import decision_engine as engine
import engine_jobs as generation

ACTIVE = ("queued", "training", "verifying", "stopping")


def connect(root):
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    db = sqlite3.connect(root / "jobs.sqlite3", timeout=5)
    db.row_factory = sqlite3.Row
    db.executescript("""
        CREATE TABLE IF NOT EXISTS jobs (
            id INTEGER PRIMARY KEY, state TEXT NOT NULL, steps INTEGER NOT NULL, rank INTEGER NOT NULL,
            created INTEGER NOT NULL, step INTEGER NOT NULL DEFAULT 0,
            baseline TEXT, evaluation TEXT, adapter TEXT, error TEXT);
        CREATE TABLE IF NOT EXISTS selection (slot INTEGER PRIMARY KEY CHECK(slot=1), job INTEGER);
        CREATE TABLE IF NOT EXISTS recipes (id TEXT PRIMARY KEY, spec TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS job_recipe (job INTEGER PRIMARY KEY, name TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS engine_jobs (
            job INTEGER PRIMARY KEY, kind TEXT NOT NULL, model TEXT NOT NULL, summary TEXT, stage TEXT, result TEXT);
    """)
    return db


def folder(root, job):
    return root / str(job)


def require_slot(db):
    if db.execute("SELECT COUNT(*) FROM jobs WHERE state IN (?,?,?,?)", ACTIVE).fetchone()[0] >= 8:
        raise ValueError("Eight runs are already pending.")


def checkpoint(directory):
    candidates = []
    for part in (directory / "checkpoints").glob("checkpoint-*"):
        n = part.name.removeprefix("checkpoint-")
        if n.isdecimal() and all((part / f).is_file() for f in ("trainer_state.json", "trainable.safetensors", "optimizer_state.safetensors")):
            candidates.append((int(n), part))
    return max(candidates)[1] if candidates else None


def status(db, root, python):
    recipe = engine.load_recipe()
    base = engine.model_path(recipe)
    selected = db.execute("SELECT job FROM selection WHERE slot=1").fetchone()
    jobs = []
    for row in db.execute("""SELECT jobs.*,job_recipe.name AS recipe_name FROM jobs LEFT JOIN job_recipe ON job_recipe.job=jobs.id
            WHERE id NOT IN (SELECT job FROM engine_jobs) AND (id IN (
                SELECT id FROM jobs WHERE id NOT IN (SELECT job FROM engine_jobs) ORDER BY id DESC LIMIT 40)
            OR id=(SELECT job FROM selection WHERE slot=1) OR state IN (?,?,?,?)) ORDER BY id DESC""", ACTIVE):
        job = dict(row)
        for field in ("baseline", "evaluation", "adapter"):
            job[field] = json.loads(job[field]) if job[field] else None
        jobs.append(job)
    choices = [dict(id=recipe["id"],name=recipe["name"],train=len(recipe["train"]),test=len(recipe["test"]))]
    for ident, name, train, test in db.execute("""SELECT id,json_extract(spec,'$.name') AS title,
            json_array_length(spec,'$.train'),json_array_length(spec,'$.test') FROM recipes ORDER BY title COLLATE NOCASE"""):
        choices.append(dict(id=ident,name=name,train=train,test=test))
    return dict(recipe=recipe["name"], recipes=choices, repo=recipe["repo"], revision=recipe["revision"], train=len(recipe["train"]),
                test=len(recipe["test"]), available=python.is_file() and engine.available(base),
                baseBytes=(base / "model.safetensors").stat().st_size if engine.available(base) else None,
                selected=selected["job"] if selected else None, jobs=jobs,
                dictating=engine.dictation_busy(root / "dictation.active"))


def recipe_for(db, ident):
    base=engine.load_recipe()
    if ident is None or ident==base["id"]:
        return base
    if not isinstance(ident,str):
        raise ValueError("Choose a saved recipe.")
    row=db.execute("SELECT spec FROM recipes WHERE id=?",(ident,)).fetchone()
    if row is None:
        raise ValueError("Choose a saved recipe.")
    return engine.validate_recipe(json.loads(row[0]))


def import_recipe(db, value):
    base=engine.load_recipe()
    if not isinstance(value,dict) or len(json.dumps(value,ensure_ascii=False).encode())>256*1024:
        raise ValueError("Choose a recipe JSON file up to 256 KiB.")
    if value.get("id")==base["id"]:
        raise ValueError("Give your recipe its own ID before importing.")
    for key in ("repo","folder","revision"):
        if value.get(key,base[key])!=base[key]:
            raise ValueError("This recipe type uses the installed multilingual Laya base.")
    required=("id","name","question","train","test")
    spec=engine.validate_recipe({**{k:base[k] for k in ("repo","folder","revision")},
                                 **{k:value.get(k) for k in required}})
    db.execute("INSERT OR REPLACE INTO recipes(id,spec) VALUES (?,?)",
               (spec["id"],json.dumps(spec,ensure_ascii=False)))


def change(db, root, cmd, python):
    op, job = cmd.get("op"), cmd.get("id")
    with db:
        db.execute("BEGIN IMMEDIATE")
        if op == "import":
            import_recipe(db,cmd.get("data"))
        elif op == "enqueue":
            steps, rank = cmd.get("steps"), cmd.get("rank")
            if type(steps) is not int or not 1 <= steps <= 64 or type(rank) is not int or rank not in (2, 4, 8):
                raise ValueError("Choose 1–64 steps and rank 2, 4 or 8.")
            recipe=recipe_for(db,cmd.get("recipe"))
            if not python.is_file() or not engine.available(engine.model_path(recipe)):
                raise ValueError("The local MLX environment and multilingual Laya snapshot are required.")
            require_slot(db)
            job = db.execute("INSERT INTO jobs (state,steps,rank,created) VALUES ('queued',?,?,?)",
                             (steps, rank, int(time.time()))).lastrowid
            directory = folder(root, job)
            directory.mkdir(mode=0o700, exist_ok=True)
            stored = db.execute("SELECT spec FROM recipes WHERE id=?", (recipe["id"],)).fetchone()
            (directory / "recipe.json").write_bytes(stored[0].encode() if stored else engine.RECIPE.read_bytes())
            db.execute("INSERT INTO job_recipe VALUES (?,?)",(job,recipe["name"]))
        elif op == "select" and job is None:
            db.execute("DELETE FROM selection")
        else:
            if type(job) is not int or job < 1:
                raise ValueError("Choose an existing run.")
            row = db.execute("SELECT state FROM jobs WHERE id=? AND id NOT IN (SELECT job FROM engine_jobs)", (job,)).fetchone()
            if row is None:
                raise ValueError("Run no longer exists.")
            state = row["state"]
            if op == "cancel" and state in ACTIVE:
                db.execute("UPDATE jobs SET state=? WHERE id=?", ("cancelled" if state == "queued" else "stopping", job))
            elif op == "resume" and state in ("cancelled", "failed", "interrupted"):
                require_slot(db)
                db.execute("UPDATE jobs SET state='queued', error=NULL WHERE id=?", (job,))
            elif op == "select" and state == "ready":
                db.execute("INSERT OR REPLACE INTO selection VALUES (1,?)", (job,))
            else:
                raise ValueError("This action is unavailable for that run.")
    return job


def wake(root, python):
    subprocess.Popen([sys.executable, "-IB", str(Path(__file__).resolve()), "--root", str(root),
                      "--python", str(python), "work"], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                     stderr=subprocess.DEVNULL, start_new_session=True)


def interrupted(db):
    with db:
        db.execute("UPDATE jobs SET state='interrupted' WHERE state IN ('training','verifying')")
        db.execute("UPDATE jobs SET state='cancelled' WHERE state='stopping'")


def recover(db, root, python):
    if not db.execute("SELECT 1 FROM jobs WHERE state IN (?,?,?,?) LIMIT 1", ACTIVE).fetchone():
        return
    with (root / "runner.lock").open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return
        interrupted(db)
        if db.execute("SELECT 1 FROM jobs WHERE state='queued' LIMIT 1").fetchone():
            wake(root, python)


def observe(db, job, line):
    if not line.startswith("WHISPERPUNK "):
        return
    event = json.loads(line[12:])
    if event.get("event") == "stage":
        with db:
            db.execute("UPDATE engine_jobs SET stage=? WHERE job=?", (event["label"], job))
    if event.get("event") == "error":
        with db:
            db.execute("UPDATE jobs SET error=? WHERE id=?", (event["message"], job))
    fields = {"step": ("step", "step"), "baseline": ("baseline", "metrics"),
              "evaluation": ("evaluation", "metrics"), "export": ("adapter", "adapter")}
    if event.get("event") in fields:
        column, key = fields[event["event"]]
        value = event[key] if column == "step" else json.dumps(event[key])
        with db:
            db.execute(f"UPDATE jobs SET {column}=? WHERE id=?", (value, job))


def read_events(db, job, events):
    while True:
        offset = events.tell()
        line = events.readline()
        if not line.endswith("\n"):
            events.seek(offset)
            return
        observe(db, job, line)


def run_phase(db, root, row, python, op, lock):
    directory = folder(root, row["id"])
    args = [str(python), "-IB", str(HERE / "engine_worker.py"), "run", str(directory)]
    log = directory / (op + ".log")
    env = {**os.environ, "HF_HUB_OFFLINE": "1", "HF_HUB_DISABLE_IMPLICIT_TOKEN": "1",
           "PYTORCH_ENABLE_MPS_FALLBACK": "1", "TOKENIZERS_PARALLELISM": "false",
           "WHISPERPUNK_TRAIN_ACTIVITY": str(root / "dictation.active")}
    # An orphaned MLX process retains this lock until it exits. A recovered queue cannot start a second trainer.
    with log.open("w") as output, log.open(errors="replace") as events, subprocess.Popen(
        args, stdin=subprocess.DEVNULL, stdout=output, stderr=subprocess.STDOUT, env=env,
        pass_fds=(lock.fileno(),), start_new_session=True
    ) as proc:
        try:
            while proc.poll() is None:
                read_events(db, row["id"], events)
                if db.execute("SELECT state FROM jobs WHERE id=?", (row["id"],)).fetchone()[0] == "stopping":
                    raise InterruptedError()
                time.sleep(.35)
            read_events(db, row["id"], events)
            if proc.returncode:
                reason = db.execute("SELECT error FROM jobs WHERE id=?", (row["id"],)).fetchone()[0]
                raise RuntimeError(reason or f"{op.capitalize()} exited with code {proc.returncode}. See {op}.log for details.")
        finally:
            if proc.poll() is None:
                try:
                    os.killpg(proc.pid, signal.SIGTERM)
                    proc.wait(4)
                except ProcessLookupError:
                    proc.wait()
                except subprocess.TimeoutExpired:
                    os.killpg(proc.pid, signal.SIGKILL)
                    proc.wait()


def work(db, root, python):
    try:
        os.nice(15)
    except PermissionError:
        # Some hosts disallow changing process priority. Dictation still gets priority at step boundaries.
        pass
    with (root / "runner.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        interrupted(db)
        while True:
            with db:
                db.execute("BEGIN IMMEDIATE")
                row = db.execute("SELECT * FROM jobs WHERE state='queued' ORDER BY id LIMIT 1").fetchone()
                if row is None:
                    return
                db.execute("UPDATE jobs SET state='training' WHERE id=?", (row["id"],))
            job, error = row["id"], None
            try:
                directory = folder(root, job)
                meta = db.execute("SELECT kind FROM engine_jobs WHERE job=?", (job,)).fetchone()
                if meta:
                    kind = meta["kind"]
                    run_phase(db, root, row, Path(sys.executable), "generate", lock)
                    receipt = generation.receipt(directory, kind)
                    with db:
                        db.execute("UPDATE engine_jobs SET result=? WHERE job=?", (json.dumps(receipt), job))
                else:
                    raise ValueError("This archived decision run used a retired trainer. Open Train in Unsloth Studio.")
                state = "ready"
            except InterruptedError:
                state = "cancelled"
            except (ValueError, OSError, RuntimeError) as exc:
                state, error = "failed", str(exc)
            with db:
                db.execute("UPDATE jobs SET state=CASE WHEN state='stopping' THEN 'cancelled' ELSE ? END,error=? WHERE id=?",
                           (state, error, job))


def predict(db, root, python, text, recipe_id=None):
    if not isinstance(text, str) or not text.strip() or len(text) > 4000:
        raise ValueError("Enter a short test utterance.")
    question = recipe_for(db, recipe_id)["question"]
    answer = generation.studio.decide(text.strip(), question["criteria"], question["instructions"])
    return {"event": "prediction", "intent": answer["choice"], "probabilities": answer["probabilities"]}



def enqueue_engine(db, root, python, cmd):
    task = generation.prepare(cmd.get("spec"), python)
    kind = task["kind"]
    # Normalize the user's dataset before reserving a queue slot. A bad row leaves no job behind.
    with tempfile.TemporaryDirectory(dir=root, prefix=".prepare-") as temporary:
        staged = Path(temporary) / "job"
        staged.mkdir(mode=0o700)
        if kind == "llm":
            task["examples"] = generation.dataset(staged, cmd.get("dataset"))
        (staged / "engine.json").write_text(json.dumps(task, ensure_ascii=False))
        with db:
            db.execute("BEGIN IMMEDIATE")
            require_slot(db)
            job = db.execute("SELECT coalesce(max(id),0)+1 FROM jobs").fetchone()[0]
            while folder(root, job).exists():
                job += 1
            db.execute("INSERT INTO jobs(id,state,steps,rank,created) VALUES (?,'queued',?,?,?)",
                       (job, task["steps"], task.get("rank",0), int(time.time())))
            summary = (Path(cmd["dataset"]).name if cmd.get("dataset") else "Uppercase example") if kind=="llm" else task["prompt"].splitlines()[0][:160]
            db.execute("INSERT INTO engine_jobs(job,kind,model,summary) VALUES (?,?,?,?)", (job,kind,task["model"],summary))
            staged.rename(folder(root, job))
    return job


def engine_request(db, root, python, cmd):
    op = cmd["op"]
    queued = None
    kinds = ("llm",) if cmd.get("scope") == "train" else ("image","video","music")
    if op == "catalog":
        return generation.options(python)
    if op == "decision" and kinds == ("llm",):
        text = cmd.get("text")
        if not isinstance(text,str) or not 0 < len(text.strip()) <= 4000:
            raise ValueError("Enter a short utterance.")
        question = engine.load_recipe()["question"]
        return generation.studio.decide(text,question["criteria"],question["instructions"])
    if op == "enqueue":
        if not isinstance(cmd.get("spec"),dict) or cmd["spec"].get("kind") not in kinds:
            raise ValueError("Choose a task in this widget.")
        queued=enqueue_engine(db, root, python, cmd)
        wake(root, python)
    elif op == "status":
        recover(db, root, python)
    else:
        job = cmd.get("id")
        if type(job) is not int or job < 1:
            raise ValueError("Choose an existing job.")
        row = db.execute("SELECT kind,state FROM engine_jobs JOIN jobs ON id=job WHERE job=?", (job,)).fetchone()
        if not row or row["kind"] not in kinds:
            raise ValueError("Choose a job in this widget.")
        if op in ("cancel","restart"):
            with db:
                db.execute("BEGIN IMMEDIATE")
                if op == "cancel":
                    changed = db.execute("""UPDATE jobs SET state=CASE state WHEN 'queued' THEN 'cancelled' ELSE 'stopping' END
                                            WHERE id=? AND state IN ('training','queued')""", (job,))
                else:
                    require_slot(db)
                    changed = db.execute("""UPDATE jobs SET state='queued', step=0, error=NULL
                                            WHERE id=? AND state IN ('failed','interrupted','cancelled')""", (job,))
                    if changed.rowcount:
                        db.execute("UPDATE engine_jobs SET result=NULL,stage=NULL WHERE job=?", (job,))
                if not changed.rowcount:
                    raise ValueError("This action is unavailable for that job.")
            if op == "restart":
                wake(root, python)
        elif op in ("artifact","try") and row["state"] == "ready":
            directory = folder(root, job)
            result = generation.receipt(directory, row["kind"])
            if op == "artifact":
                return {"kind":row["kind"], "artifact":result["artifact"]}
            text = cmd.get("text")
            if row["kind"] != "llm" or not isinstance(text,str) or not 0 < len(text.strip()) <= 4000:
                raise ValueError("Enter a prompt of up to 4,000 characters.")
            with (root / "runner.lock").open("a") as lock:
                try:
                    fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                except BlockingIOError:
                    raise ValueError("Wait for the current job to finish.")
                run = subprocess.run([sys.executable,"-IB",HERE/"engine_worker.py","try",directory],
                                     input=text, text=True, capture_output=True, timeout=180,
                                     env={**os.environ,"HF_HUB_OFFLINE":"1","HF_HUB_DISABLE_IMPLICIT_TOKEN":"1"},
                                     pass_fds=(lock.fileno(),))
            for line in run.stdout.splitlines():
                if line.startswith("WHISPERPUNK "):
                    event = json.loads(line[12:])
                    if event.get("event")=="answer" and event.get("text") and run.returncode==0:
                        return {"text":event["text"]}
                    if event.get("event")=="error":
                        raise ValueError(event["message"])
            raise ValueError("The adapter returned no answer.")
        else:
            raise ValueError("This action is unavailable for that job.")
    placeholders = ",".join("?" for _ in kinds)
    rows = db.execute(f"""SELECT id,kind,model,summary,state,stage,step,steps,error,result FROM engine_jobs
                          JOIN jobs ON job=id WHERE kind IN ({placeholders})
                          ORDER BY CASE WHEN state IN ('queued','training','stopping') THEN 0 ELSE 1 END,id DESC LIMIT 40""", kinds)
    return {"queued":queued,"jobs":[{**dict(row),"result":json.loads(row["result"]) if row["result"] else None} for row in rows]}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", required=True, type=Path)
    parser.add_argument("--python", required=True, type=Path)
    parser.add_argument("mode", choices=("widget", "engine", "hub", "studio-train", "work", "recover"))
    args = parser.parse_args()
    os.umask(0o077)
    if args.mode == "studio-train":
        import studio_training
        print(json.dumps(studio_training.dispatch(json.load(sys.stdin)), allow_nan=False))
        return
    if args.mode == "hub":
        import model_hub
        print(json.dumps(model_hub.dispatch(json.load(sys.stdin)), allow_nan=False))
        return
    with closing(connect(args.root)) as db:
        if args.mode == "work":
            work(db, args.root, args.python)
            return
        if args.mode == "recover":
            recover(db, args.root, args.python)
            return
        cmd = json.load(sys.stdin)
        op = cmd.get("op")
        if args.mode == "engine":
            result = engine_request(db, args.root, args.python, cmd)
        elif op == "template":
            result = {**engine.load_recipe(), "id":"my-voice-intent", "name":"My voice intents"}
        elif op in ("enqueue", "resume", "select") and not (op == "select" and cmd.get("id") is None):
            raise ValueError("Manage decision model training and selection in Unsloth Studio.")
        elif op == "predict":
            result = predict(db, args.root, args.python, cmd.get("text"),cmd.get("recipe"))
        else:
            if op == "status":
                recover(db, args.root, args.python)
            else:
                change(db, args.root, cmd, args.python)
                if op in ("enqueue", "resume"):
                    wake(args.root, args.python)
            result = status(db, args.root, args.python)
        print(json.dumps(result, allow_nan=False))


if __name__ == "__main__":
    try:
        main()
    except (OSError, RuntimeError, ValueError, sqlite3.Error, subprocess.SubprocessError) as error:
        print(json.dumps({"error": str(error)}))
        sys.exit(1)
