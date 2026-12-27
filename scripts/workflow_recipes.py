"""Editable, local trigger → lookup → notification recipes in the existing index database."""
from contextlib import closing
import json
import sqlite3
import threading
import time

import punkbar
import workflow_prompts as prompts

TRIGGERS = ("manual", "schedule", "files_added", "index_finished")
KEYS = {"title", "trigger", "minutes", "source", "query", "message", "enabled"}
FIELDS = {"title": 70, "query": 140, "message": 260}


def validate(plan):
    if isinstance(plan, dict) and plan.get("kind") == "prompt":
        return prompts.validate(plan)
    if not isinstance(plan, dict) or set(plan) - {"tool"} != KEYS:
        raise ValueError("Invalid workflow nodes.")
    if plan["trigger"] not in TRIGGERS or plan["source"] not in ("none", "files"):
        raise ValueError("Choose a supported trigger and source.")
    if type(plan["minutes"]) is not int or not 5 <= plan["minutes"] <= 1440 or type(plan["enabled"]) is not bool:
        raise ValueError("Choose an interval of 5–1440 minutes.")
    for key, limit in FIELDS.items():
        if not isinstance(plan[key], str) or len(plan[key]) > limit or any(ord(c)<32 for c in plan[key]):
            raise ValueError("Invalid workflow text.")
    if not plan["title"].strip() or not plan["message"].strip() or (plan["source"] == "files" and not plan["query"].strip()):
        raise ValueError("A workflow needs a name, notification and any search terms.")
    if "tool" in plan:
        punkbar.validate_tool(plan["tool"])
    return plan


def install(db):
    db.execute("""CREATE TABLE IF NOT EXISTS workflow_recipes(id INTEGER PRIMARY KEY AUTOINCREMENT,
        revision INTEGER NOT NULL, plan TEXT NOT NULL, due REAL NOT NULL)""")


def list_recipes(catalog):
    with closing(catalog.connect()) as db:
        return [{"id":r[0],"revision":r[1],"plan":json.loads(r[2]),"due":r[3],"queued":r[4]} for r in db.execute(
            """SELECT r.id,r.revision,r.plan,r.due,q.started FROM workflow_recipes r
               LEFT JOIN workflow_prompt_queue q ON q.recipe=r.id ORDER BY r.id""")]


def save(catalog, ident, revision, plan, now=None):
    plan=validate(plan)
    if type(revision) is not int or revision<0 or (ident is not None and type(ident) is not int):
        raise ValueError("Invalid workflow selection.")
    now=time.time() if now is None else now
    encoded=json.dumps(plan,ensure_ascii=False)
    with closing(catalog.connect()) as db, db:
        db.execute("BEGIN IMMEDIATE")
        previous = db.execute("SELECT revision,plan,due FROM workflow_recipes WHERE id=?", (ident,)).fetchone()
        if ident is not None and (not previous or previous["revision"] != revision):
            raise ValueError("Workflow changed. Reopen it before saving.")
        old = json.loads(previous["plan"]) if previous else {}
        if previous and old.get("kind") != plan.get("kind"):
            raise ValueError("Choose the original workflow type.")
        same_time = previous and all(old.get(k) == plan.get(k) for k in ("trigger","minutes","enabled","zone","schedule"))
        if same_time:
            due = previous["due"]
        elif plan.get("kind") == "prompt":
            due = prompts.next_due(plan,now) if plan["enabled"] else 0
            if plan["enabled"] and not due:
                raise ValueError("Choose a future date and time.")
        else:
            due = now + plan["minutes"] * 60
        if ident is None:
            if revision!=0: raise ValueError("Invalid revision for new workflow.")
            if db.execute("SELECT count(*) FROM workflow_recipes").fetchone()[0]>=128:
                raise ValueError("Workflow library is full.")
            ident=db.execute("INSERT INTO workflow_recipes(revision,plan,due) VALUES(1,?,?)",(encoded,due)).lastrowid
        elif not db.execute("UPDATE workflow_recipes SET revision=revision+1,plan=?,due=? WHERE id=? AND revision=?",
                            (encoded,due,ident,revision)).rowcount:
            raise ValueError("Workflow changed. Reopen it before applying the draft.")
        if not plan["enabled"]:
            db.execute("DELETE FROM workflow_prompt_queue WHERE recipe=? AND started=0 AND trigger='schedule'",(ident,))
        job = db.execute("SELECT started FROM workflow_prompt_queue WHERE recipe=?", (ident,)).fetchone()
    return {"id":ident,"revision":revision+1,"plan":plan,"due":due,"queued":job[0] if job else None}


def execute(db, ident, plan, trigger, now):
    from workflow_runs import record
    if plan.get("kind") == "prompt":
        prompts.enqueue(db, ident, plan, trigger, now)
        return
    # All effects and the receipt share one transaction, including scheduled and file events.
    names=[]
    if plan["source"]=="files":
        rows=db.execute("SELECT name FROM files WHERE instr(lower(name),lower(?))>0 ORDER BY id DESC LIMIT 3",
                        (plan["query"],)).fetchall()
        names=[r[0] for r in rows]
        if not names:
            record(db, "recipe-"+str(ident),trigger,"No matching files",now=now)
            return
    tool = punkbar.execute(db, plan["tool"]) if "tool" in plan else {}
    if tool.get("notice"):
        record(db, "recipe-"+str(ident), trigger, "Notification queued", len(names), tool["notice"], now=now)
        return
    detail=plan["message"]+(" · "+", ".join(names) if names else "")
    if tool.get("text") and plan["tool"]["id"] != "snippet":
        detail += " · " + tool["text"]
    notice=db.execute("INSERT INTO index_notices(kind,count,detail) VALUES('workflow',?,?)",
                      (len(names),detail[:520])).lastrowid
    outcome = "Completed" if not tool else f"Completed · {tool['count']} result(s)"
    record(db,"recipe-"+str(ident),trigger,outcome,len(names)+tool.get("count",0),notice,now=now)


def event(db, trigger, now):
    for ident,text in db.execute("SELECT id,plan FROM workflow_recipes WHERE json_extract(plan,'$.enabled')=1 AND json_extract(plan,'$.trigger')=?", (trigger,)):
        execute(db,ident,json.loads(text),"event",now)


def tick(catalog, now=None):
    now=time.time() if now is None else now
    with closing(catalog.connect()) as db, db:
        db.execute("BEGIN IMMEDIATE")
        for ident,text,due in list(db.execute("""SELECT id,plan,due FROM workflow_recipes WHERE due>0 AND due<=? AND
                json_extract(plan,'$.enabled')=1 AND json_extract(plan,'$.trigger')='schedule'""",(now,))):
            plan=json.loads(text)
            execute(db,ident,plan,"schedule",now)
            following = prompts.next_due(plan, now, due) if plan.get("kind") == "prompt" else now+60*plan["minutes"]
            db.execute("UPDATE workflow_recipes SET due=? WHERE id=?",(following,ident))
        row=db.execute("""SELECT min(due) FROM workflow_recipes WHERE due>0 AND json_extract(plan,'$.enabled')=1
                          AND json_extract(plan,'$.trigger')='schedule'""").fetchone()
    return max(1,min(3600,(row[0]-now) if row[0] is not None else 3600))


class Recipes:
    def __init__(self,catalog,busy=lambda:False):
        self.catalog=catalog
        self.busy=busy
        self.wake=threading.Event()
        self.prompt_wake=threading.Event()

    def prompt_loop(self):
        recovered = False
        while True:
            self.prompt_wake.clear()
            try:
                if not recovered:
                    prompts.recover(self.catalog)
                    recovered = True
                if not self.busy() and prompts.run_one(self.catalog):
                    continue
            except sqlite3.Error:
                self.prompt_wake.wait(5)
                continue
            self.prompt_wake.wait(5 if self.busy() else 60)

    def run(self):
        threading.Thread(target=self.prompt_loop,daemon=True).start()
        while True:
            self.wake.clear()
            try:
                delay=tick(self.catalog)
                self.catalog.notices.wake.set()
                self.prompt_wake.set()
            except sqlite3.Error:
                delay=30
            self.wake.wait(min(60,delay))

    def command(self, request):
        op=request["action"]
        if op=="list": return list_recipes(self.catalog)
        if op=="models": return prompts.models()
        if op=="answer":
            with closing(self.catalog.connect()) as db:
                row=db.execute("SELECT body FROM workflow_prompt_results WHERE run=?", (request["run"],)).fetchone()
            if not row: raise ValueError("This answer is no longer in recent history.")
            return row[0]
        if op=="delete":
            with closing(self.catalog.connect()) as db, db:
                db.execute("BEGIN IMMEDIATE")
                if db.execute("SELECT 1 FROM workflow_prompt_queue WHERE recipe=? AND started=1",(request["recipe"],)).fetchone():
                    raise ValueError("Wait for the running task to finish before deleting it.")
                if not db.execute("DELETE FROM workflow_recipes WHERE id=? AND revision=?", (request["recipe"],request["revision"])).rowcount:
                    raise ValueError("Workflow changed. Reopen it before deleting.")
            self.wake.set()
            return True
        if op=="save":
            result=save(self.catalog,request.get("recipe"),request["revision"],request["plan"])
            self.wake.set()
            return result
        if op=="run":
            with closing(self.catalog.connect()) as db, db:
                db.execute("BEGIN IMMEDIATE")
                row=db.execute("SELECT plan FROM workflow_recipes WHERE id=?",(request["recipe"],)).fetchone()
                if row is None:raise ValueError("Unknown workflow.")
                execute(db,request["recipe"],json.loads(row[0]),"manual",time.time())
            self.catalog.notices.wake.set()
            self.prompt_wake.set()
            return True
        raise ValueError("Unknown workflow action.")
