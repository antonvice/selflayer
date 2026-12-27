"""Private newline-delimited IPC with the owning Selflayer process."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
import fcntl
import json
import os
from pathlib import Path
import sqlite3
import sys
import threading
import time

from launcher_files import Catalog
from workflows import MailWorkflow
from order_tracking import Orders
from gmail_triage import GmailTriage, search_mail
import workflow_runs
import punkbar
from workflow_recipes import Recipes
from launcher_jobs import IDLE_SECONDS, background_thread
from launcher_embeddings import Embeddings
from launcher_media import thumbnail
from launcher_tabs import FIRST_TAB_ID, OpenTabs


def attachments(catalog, ids, tabs=None):
    from launcher_files import kind
    from launcher_embeddings import doc_samples
    if not isinstance(ids, list) or not 1 <= len(ids) <= 4 or any(type(n) is not int or n < 1 for n in ids) or len(set(ids)) != len(ids):
        raise ValueError("Choose up to four distinct files.")
    results = []
    for ident in ids:
        if ident >= FIRST_TAB_ID and tabs is not None:
            results.append(tabs.attachment(ident))
            continue
        path = Path(catalog.resolve_id(ident))
        info = path.stat()
        if getattr(info, "st_flags", 0) & 0x40000000:
            raise ValueError(f"Download {path.name} from iCloud first.")
        media = kind(path, info.st_size)
        if media == "text":
            with path.open("rb") as source:
                data = source.read(3001)
            if b"\0" in data:
                raise ValueError(f"{path.name} contains binary data.")
            text = data[:3000].decode("utf-8-sig", "replace")
            excerpt = len(data) > 3000
            if len(text.encode()) > 3000:
                text = text.encode()[:3000].decode("utf-8", "ignore")
                excerpt = True
        elif media == "document":
            chunks, count = [], 0
            with closing(doc_samples(path, render_scans=False)) as samples:
                for chunk in samples:
                    if isinstance(chunk, str):
                        chunks.append(chunk)
                        count += len(chunk.encode())
                        if count >= 3000:
                            break
            text = "\n".join(chunks).encode()[:3000].decode("utf-8","ignore")
            excerpt = True  # Document extraction samples pages, slides or sheets.
        else:
            raise ValueError(f"{path.name} needs a text or document attachment. Use a screenshot for visual content.")
        if not text.strip():
            raise ValueError(f"No readable text in {path.name}.")
        # Reject a file replaced or moved while its content was being prepared.
        current = path.stat()
        if not catalog.live(path) or (info.st_ino, info.st_mtime_ns, info.st_size) != (current.st_ino, current.st_mtime_ns, current.st_size):
            raise ValueError(f"{path.name} changed. Select it again.")
        results.append({"id":ident, "name":path.name, "text":text, "excerpt":excerpt})
    return results

ROOT = Path.home() / "Library/Application Support/Whisperpunk/Search"


def main():
    os.umask(0o077)
    index = Path(sys.argv[1]) if len(sys.argv) > 1 else ROOT
    roots = [Path(p).resolve() for p in sys.argv[2:]] or [Path.home().resolve()]
    if len(sys.argv) <= 2:
        cloud = Path.home() / "Library/Mobile Documents/com~apple~CloudDocs"
        roots.append(cloud)
        extra = index / "folders.json"
        if extra.exists():
            try:
                values = json.loads(extra.read_text())
                if isinstance(values,list):
                    roots.extend(Path(p).expanduser().resolve() for p in values
                                 if isinstance(p,str) and Path(p).expanduser().is_absolute())
            except (OSError,ValueError,RuntimeError):
                print("Launcher: could not read search folders",file=sys.stderr)
        roots = list(dict.fromkeys(roots))
    from launcher_monitor import Monitor
    monitor = Monitor()
    cat = Catalog(index, roots)
    vectors = Embeddings(cat,ROOT/"model")
    tabs = OpenTabs()
    mail = MailWorkflow(cat,busy=vectors.paused.is_set)
    triage = GmailTriage(cat, Path(os.environ.get("WHISPERPUNK_HARNESS_DIR", index / "Harness")).parent / "GmailTriage",
                         busy=vectors.paused.is_set)
    orders = Orders(cat, triage)
    triage.orders = orders
    output = threading.Lock()
    def send(message):
        with output:
            print(json.dumps(message,allow_nan=False),flush=True)
    # Main and development builds can read the same corpus. Only one may publish.
    lockfile = (index/"writer.lock").open("a")
    recipes = Recipes(cat,busy=vectors.paused.is_set)
    def workflow_rows():
        heartbeat, gmail = mail.control("status"), triage.control()
        shipments = orders.control()
        def schedule(state):
            return (state["due"] or time.time()) if state["enabled"] else None

        with closing(cat.connect()) as db:
            active = db.execute("SELECT enabled FROM index_workflow").fetchone()[0]
            data = [
                ("mail", "Mail heartbeat", schedule(heartbeat), "Paused", bool(heartbeat["enabled"])),
                ("triage", "Gmail triage", schedule(gmail), "Manual", bool(gmail["connected"])),
                ("orders", "Order tracking", schedule(shipments), "Paused", bool(shipments["enabled"])),
                ("index", "Index alerts", None, "On index events" if active else "Paused", False),
            ]
            for ident, saved, due in db.execute("SELECT id,plan,due FROM workflow_recipes ORDER BY id"):
                plan = json.loads(saved)
                mode = plan["trigger"]
                timing = "Paused" if not plan["enabled"] else {
                    "manual":"Manual", "schedule":"Scheduled", "files_added":"On new files",
                    "index_finished":"On index completion"}[mode]
                if plan.get("kind") == "prompt" and timing == "Scheduled" and not due:
                    timing = "Completed"
                data.append((f"recipe-{ident}", plan["title"], due if timing == "Scheduled" else None, timing, True))
            latest = dict()
            for workflow, finished, result in db.execute(
                "SELECT workflow,finished,result FROM workflow_runs ORDER BY id DESC"):
                latest.setdefault(workflow, (finished, result))
        return [{"id":ident,"kind":"workflow","name":name,"path":"Workflows",
                 "next":due,"timing":timing,"runnable":can_run,
                 "runLabel":f"Run Gmail triage ({gmail['mode']})" if ident=="triage" else "Run now",
                 "lastRun":latest.get(ident, (None, "Never run"))[0],
                 "lastOutcome":latest.get(ident, (None, "Never run"))[1]}
                for ident, name, due, timing, can_run in data]

    def index_loop():
        background_thread()
        try:
            fcntl.flock(lockfile,fcntl.LOCK_EX|fcntl.LOCK_NB)
        except BlockingIOError:
            cat.scanning = False
            vectors.phase = "shared"
            fcntl.flock(lockfile,fcntl.LOCK_EX)
        try:
            tabs.serve(index, vectors)
        except OSError as exc:
            print("Launcher: browser tab connection unavailable (" + type(exc).__name__ + ")", file=sys.stderr)
        try:
            cat.migrate_policy()
        except sqlite3.Error as exc:
            # The regular crawl also reconciles policy changes in place.
            print("Launcher: file policy migration "+type(exc).__name__,file=sys.stderr)
        for child in index.glob(".building-*"):
            import shutil
            shutil.rmtree(child,ignore_errors=True)
        stop = threading.Event()
        rescan = threading.Event()
        threading.Thread(target=cat.notices.run,args=(cat.connect,lambda notice:send({"notice":notice})),daemon=True).start()
        threading.Thread(target=mail.run,daemon=True).start()
        threading.Thread(target=orders.run,daemon=True).start()
        threading.Thread(target=triage.run,daemon=True).start()
        threading.Thread(target=recipes.run,daemon=True).start()
        threading.Thread(target=punkbar.watch,args=(cat,),daemon=True).start()
        threading.Thread(target=cat.watch,args=(stop,rescan),daemon=True).start()
        threading.Thread(target=vectors.run,daemon=True).start()
        while True:
            rescan.clear()
            try:
                cat.scan()
            except Exception as exc:
                print("Launcher: file scan " + type(exc).__name__,file=sys.stderr)
            rescan.wait(12*3600 if cat.watching else 900)
    threading.Thread(target=index_loop,daemon=True).start()
    activity_version = -1
    latest_semantic = 0
    latest_mail = 0
    latest_translation = 0
    def answer(request):
        try:
            op = request["op"]
            if op in {"lexical","semantic"}:
                q = request["query"].strip()[:512]
                n = 50 if request.get("limit")==50 else 10
                source = request.get("source")
                if not q or source == "tabs":
                    rows = []
                elif op == "lexical":
                    rows = cat.lexical(q,n)
                elif request["id"] != latest_semantic:
                    rows = []
                else:
                    rows = cat.lexical(q,n,use_spotlight=True)
                    if len(rows)<n and len(q)>=2 and request["id"] == latest_semantic:
                        more = vectors.search(q,n)
                        seen = {r["id"] for r in rows}
                        # Exact/prefix filename hits stay first. Semantic hits fill open slots.
                        rows += [r for r in more if r["id"] not in seen]
                tab_vector = None
                if op == "semantic" and q and source != "files" and vectors.model is not None and not vectors.paused.is_set():
                    with tabs.changed:
                        searchable = any(r["vector"] is not None for r in tabs.rows.values())
                    if searchable:
                        try:
                            tab_vector = vectors.query_vector(q)[0]
                        except (RuntimeError,OSError,ValueError):
                            tab_vector = None
                tab_rows = []
                if source != "files":
                    tab_rows = tabs.search(q,n,tab_vector) if q else tabs.list_open(n) if source == "tabs" else []
                value = {"rows":rows[:n], "tabs":tab_rows}
            elif op == "monitor":
                value = monitor.sample()
            elif op == "progress":
                value = {"counts":cat.counts(),"scanning":cat.scanning,"watching":cat.watching,
                         "phase":vectors.phase,"idleSeconds":IDLE_SECONDS,"revision":cat.revision+tabs.revision}
            elif op == "resolve":
                value = cat.resolve_id(request["file"])
            elif op == "attach":
                value = attachments(cat, request["files"], tabs)
            elif op == "tab_focus":
                value = tabs.focus(request["file"])
            elif op == "tab_question":
                value = tabs.question(request["query"][:512], vectors)
            elif op == "thumb":
                path = Path(cat.resolve_id(request["file"]))
                from launcher_files import kind
                value = thumbnail(path) if kind(path,path.stat().st_size)=="image" else None
            elif op == "pause":
                value = None
            elif op == "notice_ack":
                with closing(cat.connect()) as db:
                    cat.notices.acknowledge(db, request["notice"], request.get("outcome", "unreported"))
                value = None
            elif op == "bar":
                action = request["action"]
                if action == "translate":
                    from translation import translate
                    value = translate(request["query"]) if request["id"] == latest_translation else None
                elif action == "workflows":
                    value = workflow_rows()
                elif action == "workflow_run":
                    ident = request.get("workflow")
                    if ident == "mail" and mail.control("status")["enabled"]:
                        value = mail.control("run")
                    elif ident == "orders":
                        value = orders.control("refresh")
                    elif ident == "triage":
                        value = triage.control("triage_run")
                    elif isinstance(ident, str) and ident.startswith("recipe-"):
                        value = recipes.command({"action":"run","recipe":int(ident[7:])})
                    else:
                        raise ValueError("This workflow cannot be run manually.")
                else:
                    value = punkbar.command(cat, request)
            elif op == "recipe":
                value=recipes.command(request)
            elif op == "orders":
                value = orders.control(request["action"],request.get("shipment"),details=True)
            elif op == "workflow":
                action = request["action"]
                triage_action = action.startswith("triage_")
                if triage_action:
                    triage.control(action)
                value = workflow_runs.control(cat, mail, "status" if triage_action else action, request.get("minutes"))
                value["triage"] = triage.control()
                value["orders"] = orders.control()
            elif op == "gmail_search":
                value = None
                if request["id"] == latest_mail:
                    value = search_mail(triage.gmail, mail.source, request["query"], request["inbox"], request["limit"])
            elif op == "mail_workflow":
                value = mail.control(request["action"])
            else:
                raise ValueError("Unknown launcher request")
            result = {"id":request["id"],"value":value}
        except Exception as error:
            result = {"id":request["id"],"error":str(error) if isinstance(error,ValueError) else type(error).__name__}
        send(result)
    # A model call or image decoder must never hold up the next filename search.
    with ThreadPoolExecutor(2) as quick, ThreadPoolExecutor(1) as semantic, ThreadPoolExecutor(2) as images, ThreadPoolExecutor(1) as mail_search, ThreadPoolExecutor(1) as translations:
        for line in sys.stdin:
            req = json.loads(line)
            if req["op"] == "pause":
                if req["version"] > activity_version:
                    activity_version = req["version"]
                    (vectors.paused.set if req["busy"] else vectors.paused.clear)()
                answer(req)
            elif req["op"] == "semantic":
                latest_semantic = req["id"]
                semantic.submit(answer,req)
            elif req["op"] == "bar" and req.get("action") == "translate":
                latest_translation = req["id"]
                translations.submit(answer, req)
            elif req["op"] == "gmail_search":
                latest_mail = req["id"]
                mail_search.submit(answer, req)
            elif req["op"] in ("thumb","attach"):
                images.submit(answer,req)
            else:
                quick.submit(answer,req)
        # EOF is the parent app exiting. A macOS permission sheet can leave a
        # directory worker blocked indefinitely. SQLite commits and index renames
        # are atomic, so the next process can safely resume the last generation.
        os._exit(0)


if __name__ == "__main__":
    main()
