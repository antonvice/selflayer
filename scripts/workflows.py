"""Selflayer's scheduled and manual mail check. The catalogue writer owns execution."""

from contextlib import closing
from email.parser import Parser
from email.utils import parsedate_to_datetime
import hashlib
import json
import math
import os
from pathlib import Path
import socket
import sqlite3
import threading
import time
from urllib.request import build_opener, ProxyHandler, Request
from setup_studio import HERMES_MODEL, NoRedirect, warm
from studio_api import CHAT
from launcher_jobs import idle_clock
import workflow_runs
from workflow_telegram import notify_owner, owner_config, RetryAfter

HOUR = 3600
INTERVALS = (5, 15, 30, 60, 180)

def index_updated(source):
    marker=source.parent/"gmail-sync-status.json"
    try:
        info=marker.stat()
        if info.st_size<=65536:
            data=json.loads(marker.read_bytes())
            stamp=data.get("updated") if isinstance(data,dict) else None
            if type(stamp) in (int,float) and math.isfinite(stamp) and stamp>0:
                return stamp
        return info.st_mtime
    except (OSError,ValueError,OverflowError):
        return None


def indexes(values, count):
    if (not isinstance(values, list) or any(type(i) is not int or not 0 <= i < count for i in values)
            or len(set(values)) != len(values)):
        raise ValueError("Invalid classification")
    return set(values)


class EngineBusy(RuntimeError):
    pass


def classify_local(messages, address=None):
    if not 1 <= len(messages) <= 2 or any(not isinstance(s, str) or not s.strip() or len(s)>1600 for s in messages):
        raise ValueError("The local mail batch is too large or empty.")
    address = address or os.environ.get("WHISPERPUNK_ENGINE_SOCKET")
    if not address:
        raise RuntimeError("Open Selflayer to use its 4B engine.")
    with socket.socket(socket.AF_UNIX) as client:
        client.settimeout(1)
        client.connect(str(address))
        client.settimeout(80)
        client.sendall(json.dumps({"version":1,"mail":messages},ensure_ascii=False).encode())
        client.shutdown(socket.SHUT_WR)
        with client.makefile("rb") as stream:
            reply=stream.read(8193)
    if len(reply)>8192:
        raise ValueError("Oversized classification")
    response=json.loads(reply)
    if not isinstance(response,dict) or response.get("version")!=1:
        raise ValueError("Unknown engine response")
    if response.get("error")=="busy":
        raise EngineBusy("Waiting for the local engine")
    if response.get("error")=="pressure":
        raise EngineBusy("Waiting for memory or cooling")
    if response.get("error") or response.get("model") not in (CHAT, "qwen3.5:4b"):
        raise RuntimeError("The selected local engine is unavailable.")
    return indexes(response.get("important"),len(messages))


def classify(messages):
    key = warm(HERMES_MODEL)
    system = (Path(__file__).parent / "recipes/mail-priority.txt").read_text().strip()
    payload = {
        "model": HERMES_MODEL,
        "messages": [
            {"role": "system", "content": system},
            {"role": "user", "content": json.dumps(messages, ensure_ascii=False)},
        ],
        "temperature": 0,
        "max_tokens": 320,
        "chat_template_kwargs": {"enable_thinking": False},
        "reasoning_effort": "none",
        "tool_choice": "none",
        "enabled_tools": [],
        "response_format": {"type": "json_object"},
    }
    request = Request(
        "http://127.0.0.1:8888/v1/chat/completions",
        data=json.dumps(payload).encode(),
        headers={"Content-Type": "application/json", "Authorization": "Bearer " + key},
    )
    with build_opener(ProxyHandler({}), NoRedirect()).open(
        request, timeout=100
    ) as response:
        answer = json.load(response)["choices"][0]["message"]["content"]
    return indexes(json.loads(answer)["important"],len(messages))


def away():
    clock = idle_clock()
    return clock is not None and clock(0, 0xFFFFFFFF) >= 300


def gmail_allowed():
    root=os.environ.get("WHISPERPUNK_HARNESS_DIR")
    if not root: return True
    try: return json.loads((Path(root)/"config.json").read_bytes()).get("gmail", True) is True
    except FileNotFoundError: return True
    except (OSError,ValueError,AttributeError): return False


class MailWorkflow:
    def __init__(
        self,
        catalog,
        source=None,
        decide=classify,
        is_away=away,
        notify=notify_owner,
        busy=None,
    ):
        self.catalog, self.decide = catalog, decide
        self.is_away, self.notify = is_away, notify
        self.busy = busy
        self.source = source or Path.home() / ".hermes/leann/corpus.sqlite"
        self.wake = threading.Event()
        with closing(catalog.connect()) as db, db:
            db.execute("""CREATE TABLE IF NOT EXISTS mail_workflow(
                id INTEGER PRIMARY KEY CHECK(id=1), enabled INTEGER, since REAL, cursor INTEGER,
                due REAL, generation INTEGER, last_run REAL, status TEXT)""")
            db.execute(
                "INSERT OR IGNORE INTO mail_workflow VALUES(1,0,0,0,0,0,0,'Off')"
            )
            db.execute("CREATE TABLE IF NOT EXISTS mail_seen(digest TEXT PRIMARY KEY)")
            db.execute(
                "CREATE TABLE IF NOT EXISTS mail_telegram_setting(id INTEGER PRIMARY KEY,enabled INTEGER)"
            )
            db.execute("INSERT OR IGNORE INTO mail_telegram_setting VALUES(1,0)")
            db.execute("""CREATE TABLE IF NOT EXISTS mail_engine(
                id INTEGER PRIMARY KEY CHECK(id=1), name TEXT NOT NULL CHECK(name IN ('studio','gguf')))""")
            db.execute("INSERT OR IGNORE INTO mail_engine VALUES(1,'gguf')")
            db.execute("""CREATE TABLE IF NOT EXISTS mail_telegram(id INTEGER PRIMARY KEY,body TEXT,
                       state TEXT,due REAL,receipt INTEGER)""")

    def corpus(self):
        return sqlite3.connect(self.source.as_uri() + "?mode=ro", uri=True, timeout=5)

    def control(self, action, now=None, minutes=None):
        now = time.time() if now is None else now
        with closing(self.catalog.connect()) as db, db:
            if action != "status":
                db.execute("BEGIN IMMEDIATE")
            interval = db.execute("SELECT minutes FROM mail_schedule WHERE id=1").fetchone()[0] * 60
            if action == "interval":
                if type(minutes) is not int or minutes not in INTERVALS:
                    raise ValueError("Choose a listed check interval.")
                db.execute("UPDATE mail_schedule SET minutes=?, trigger='schedule' WHERE id=1", (minutes,))
                db.execute("""UPDATE mail_workflow SET due=?, generation=generation+1,
                           status='Watching' WHERE id=1 AND enabled=1""", (now + minutes*60,))
            elif action in ("engine_studio","engine_gguf"):
                name=action.removeprefix("engine_")
                changed=db.execute("UPDATE mail_engine SET name=? WHERE id=1 AND name!=?",(name,name)).rowcount
                if changed:
                    db.execute("""UPDATE mail_workflow SET generation=generation+1,
                        due=CASE WHEN status='Checking' THEN min(due,?) ELSE due END,
                        status=CASE WHEN status='Checking' THEN 'Queued' ELSE status END
                        WHERE id=1 AND enabled=1""",(now,))
            elif action == "enable":
                if not gmail_allowed(): raise ValueError("Enable the Gmail index in Harness first.")
                with closing(self.corpus()) as mail:
                    cursor = mail.execute(
                        "SELECT COALESCE(MAX(rowid),0) FROM documents"
                    ).fetchone()[0]
                enabled = db.execute(
                    """UPDATE mail_workflow SET enabled=1,since=?,cursor=?,due=?,generation=generation+1,
                           status='Watching' WHERE id=1 AND enabled=0""",
                    (now, cursor, now + interval),
                ).rowcount
                if enabled:
                    db.execute("UPDATE mail_schedule SET trigger='schedule' WHERE id=1")
            elif action == "disable":
                db.execute(
                    "UPDATE mail_workflow SET enabled=0,generation=generation+1,status='Off' WHERE id=1"
                )
                db.execute("""UPDATE workflow_runs SET telegram='cancelled' WHERE notice IN
                           (SELECT id FROM mail_telegram WHERE state='queued')""")
                db.execute("DELETE FROM mail_telegram WHERE state='queued'")
            elif action in ("away_on", "away_off"):
                if action == "away_on":
                    owner_config()
                else:
                    db.execute("""UPDATE workflow_runs SET telegram='cancelled' WHERE notice IN
                               (SELECT id FROM mail_telegram WHERE state='queued')""")
                    db.execute("DELETE FROM mail_telegram WHERE state='queued'")
                db.execute(
                    "UPDATE mail_telegram_setting SET enabled=? WHERE id=1",
                    (action == "away_on",),
                )
            elif action == "run":
                db.execute("""UPDATE mail_schedule SET trigger='manual' WHERE id=1 AND
                           (SELECT enabled FROM mail_workflow WHERE id=1)""")
                db.execute(
                    "UPDATE mail_workflow SET due=0,status='Queued' WHERE id=1 AND enabled=1"
                )
            elif action != "status":
                raise ValueError("Unknown workflow action")
            state = dict(
                db.execute(
                    "SELECT enabled,last_run AS lastRun,due,status FROM mail_workflow"
                ).fetchone()
            )
            state["minutes"] = db.execute("SELECT minutes FROM mail_schedule WHERE id=1").fetchone()[0]
            state["engine"] = db.execute("SELECT name FROM mail_engine WHERE id=1").fetchone()[0]
            state["indexUpdated"] = index_updated(self.source)
            state["telegram"] = bool(
                db.execute(
                    "SELECT enabled FROM mail_telegram_setting WHERE id=1"
                ).fetchone()[0]
            )
        if action != "status":
            self.wake.set()
        return state

    def tick(self, now):
        with closing(self.catalog.connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            state = db.execute("SELECT * FROM mail_workflow WHERE id=1").fetchone()
            if not state["enabled"] or state["due"] > now:
                return (
                    min(HOUR, max(1, state["due"] - now)) if state["enabled"] else HOUR
                )
            if not gmail_allowed():
                db.execute("UPDATE mail_workflow SET status='Gmail tool disabled' WHERE id=1")
                return 60
            if self.busy and self.busy():
                return 15
            minutes, trigger = db.execute("SELECT minutes, trigger FROM mail_schedule WHERE id=1").fetchone()
            engine = db.execute("SELECT name FROM mail_engine WHERE id=1").fetchone()[0]
            period = minutes * 60
            db.execute("UPDATE mail_schedule SET trigger='schedule' WHERE id=1")
            db.execute(
                "UPDATE mail_workflow SET due=?, status='Checking' WHERE id=1",
                (now + period,),
            )
        gen = state["generation"]
        try:
            cursor = state["cursor"]
            candidates = []
            with closing(self.corpus()) as mail, closing(self.catalog.connect()) as db:
                rows = mail.execute(
                    """SELECT rowid,source FROM documents WHERE rowid>? AND source GLOB 'gmail:*'
                                     ORDER BY rowid LIMIT 512""",
                    (cursor,),
                )
                for rowid, source in rows:
                    cursor = rowid
                    digest = hashlib.sha256(source.encode()).hexdigest()
                    if db.execute(
                        "SELECT 1 FROM mail_seen WHERE digest=?", (digest,)
                    ).fetchone():
                        continue
                    chunk = mail.execute(
                        """SELECT text FROM chunks WHERE source=?
                            AND json_extract(metadata,'$.offset')=0 LIMIT 1""",
                        (source,),
                    ).fetchone()
                    if not chunk:
                        continue
                    mail_text = chunk[0][:1600]
                    headers = Parser().parsestr(mail_text, headersonly=True)
                    try:
                        received = parsedate_to_datetime(
                            headers.get("Date", "")
                        ).timestamp()
                    except (TypeError, ValueError, OverflowError):
                        continue
                    # An importer can backfill years of old mail today.
                    if received < int(state["since"]):
                        continue
                    subject = " ".join(
                        str(headers.get("Subject", "New message")).split()
                    )[:100]
                    candidates.append((digest, subject, mail_text))
                    if len(candidates) == (2 if engine=="gguf" else 8):
                        break
                backlog = mail.execute(
                    "SELECT 1 FROM documents WHERE rowid>? AND source GLOB 'gmail:*' LIMIT 1",
                    (cursor,),
                ).fetchone()
            decide = classify_local if engine=="gguf" else self.decide
            important = decide([row[2] for row in candidates]) if candidates else set()
            updated = index_updated(self.source)
            stale = updated is not None and now-updated>6*HOUR
            with closing(self.catalog.connect()) as db, db:
                # Outbox, cursor and deduplication move together, including after retries.
                changed = db.execute(
                    """UPDATE mail_workflow SET cursor=?,last_run=?,status=?,
                   due=min(due,?) WHERE id=1 AND enabled=1 AND generation=?""",
                    (
                        cursor,
                        now,
                        "Watching · mail sync stale" if stale else "Watching",
                        now + (3 if backlog else period),
                        gen,
                    ),
                ).rowcount
                if changed:
                    db.executemany(
                        "INSERT OR IGNORE INTO mail_seen VALUES(?)",
                        [(r[0],) for r in candidates],
                    )
                    notice = None
                    send_away = False
                    if important:
                        subject = candidates[min(important)][1]
                        notice = db.execute(
                            "INSERT INTO index_notices(kind,count,detail) VALUES('important_mail',?,?)",
                            (len(important), subject),
                        ).lastrowid
                        if (
                            db.execute(
                                "SELECT enabled FROM mail_telegram_setting WHERE id=1"
                            ).fetchone()[0]
                            and self.is_away()
                        ):
                            send_away = True
                            body = (
                                subject
                                if len(important) == 1
                                else f"{subject} (+{len(important) - 1} more)"
                            )
                            db.execute(
                                "INSERT INTO mail_telegram VALUES(?,?,'queued',?,NULL)",
                                (notice, body, now),
                            )
                    workflow_runs.record(db, "mail", trigger, "important" if important else
                        "stale" if stale else "quiet", len(important), notice, send_away, now)
                    if backlog:
                        db.execute("UPDATE mail_schedule SET trigger='backlog' WHERE id=1 AND trigger='schedule'")
            if changed and important:
                self.catalog.notices.wake.set()
        except EngineBusy as busy:
            # Foreground work can interrupt inference after it starts. Keep the same cursor and trigger.
            with closing(self.catalog.connect()) as db, db:
                changed=db.execute("""UPDATE mail_workflow SET status=?,
                    due=min(due,?) WHERE id=1 AND enabled=1 AND generation=?""",
                    (str(busy) or "Waiting for the local engine",now+15,gen)).rowcount
                if changed:
                    db.execute("UPDATE mail_schedule SET trigger=? WHERE id=1 AND trigger='schedule'",(trigger,))
            return 15
        except (
            OSError,
            sqlite3.Error,
            ValueError,
            KeyError,
            IndexError,
            TypeError,
            RuntimeError,
        ):
            with closing(self.catalog.connect()) as db, db:
                changed = db.execute(
                    """UPDATE mail_workflow SET status=?,due=min(due,?)
                        WHERE id=1 AND generation=? AND enabled=1""",
                    ("Retrying local index or " + ("Selflayer 4B" if engine=="gguf" else "Studio"), now + 300, gen),
                ).rowcount
                if changed:
                    db.execute("UPDATE mail_schedule SET trigger='retry' WHERE id=1 AND trigger!='manual'")
                    workflow_runs.record(db, "mail", trigger, "retrying", now=now)
        return 1

    def deliver(self, now):
        # Once the request is in flight Telegram offers no idempotency key. Preserve uncertain
        # receipts on restart instead of posting a second private alert.
        with closing(self.catalog.connect()) as db, db:
            row = db.execute(
                """UPDATE mail_telegram SET state='sending' WHERE id=(SELECT id FROM mail_telegram
                           WHERE state='queued' AND due<=? ORDER BY id LIMIT 1) RETURNING id,body""",
                (now,),
            ).fetchone()
        if row:
            state, due, receipt = "delivered", now, None
            try:
                receipt = self.notify("Important mail", row["body"])
            except RetryAfter as err:
                state, due = "queued", now + err.args[0]
            except (OSError, ValueError, RuntimeError):
                state = "unconfirmed"
            with closing(self.catalog.connect()) as db, db:
                db.execute(
                    "UPDATE mail_telegram SET state=?,due=?,receipt=?,body=CASE WHEN ?='queued' THEN body ELSE '' END WHERE id=?",
                    (state, due, receipt, state, row["id"]),
                )
                db.execute(
                    "UPDATE workflow_runs SET telegram=?,telegram_receipt=? WHERE notice=?",
                    (state, receipt, row["id"]),
                )
                db.execute(
                    "DELETE FROM mail_telegram WHERE state='delivered' AND due<?",
                    (now - 30 * 86400,),
                )
        with closing(self.catalog.connect()) as db:
            next_due = db.execute(
                "SELECT MIN(due) FROM mail_telegram WHERE state='queued'"
            ).fetchone()[0]
        return HOUR if next_due is None else max(1, next_due - now)

    def recover(self):
        # Only the writer runs recovery. A crash before committing the mailbox cursor
        # can replay this read, and an in-flight Telegram send has an unknown outcome.
        with closing(self.catalog.connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            changed = db.execute("""UPDATE mail_workflow SET due=0,status='Queued'
                                 WHERE id=1 AND enabled=1 AND status='Checking'""").rowcount
            if changed:
                db.execute("UPDATE mail_schedule SET trigger='retry' WHERE id=1 AND trigger!='manual'")
            db.execute("""UPDATE workflow_runs SET telegram='unconfirmed' WHERE notice IN
                       (SELECT id FROM mail_telegram WHERE state='sending')""")
            db.execute(
                "UPDATE mail_telegram SET state='unconfirmed',body='' WHERE state='sending'"
            )

    def run(self):
        self.recover()
        while True:
            self.wake.clear()
            try:
                delay = min(self.tick(time.time()), self.deliver(time.time()))
            except sqlite3.Error:
                delay = 15
            # Wall-clock deadlines can pass during sleep or change in another app build.
            self.wake.wait(min(delay, 60))
