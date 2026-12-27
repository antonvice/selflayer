"""Local workflow history. Store counts and provider receipts without mail or file content."""
from contextlib import closing
import time
import workflow_recipes
import workflow_prompts
import punkbar


def install(db):
    workflow_recipes.install(db)
    punkbar.install(db)
    db.execute("""CREATE TABLE IF NOT EXISTS workflow_runs(
        id INTEGER PRIMARY KEY, workflow TEXT NOT NULL, trigger TEXT NOT NULL,
        finished REAL NOT NULL, result TEXT NOT NULL, matches INTEGER NOT NULL,
        notice INTEGER UNIQUE, macos TEXT, telegram TEXT, telegram_receipt INTEGER)""")
    workflow_prompts.install(db)
    db.execute("""CREATE TABLE IF NOT EXISTS index_workflow(
        id INTEGER PRIMARY KEY CHECK(id=1), enabled INTEGER NOT NULL)""")
    db.execute("INSERT OR IGNORE INTO index_workflow VALUES(1,0)")
    # Separate from mail_workflow so older app builds can still open their shared catalogue.
    db.execute("""CREATE TABLE IF NOT EXISTS mail_schedule(
        id INTEGER PRIMARY KEY CHECK(id=1), minutes INTEGER NOT NULL, trigger TEXT NOT NULL)""")
    db.execute("INSERT OR IGNORE INTO mail_schedule VALUES(1,60,'schedule')")


def record(db, workflow, trigger, result, matches=0, notice=None, telegram=False, now=None):
    ident = db.execute("""INSERT INTO workflow_runs(workflow,trigger,finished,result,matches,notice,macos,telegram)
        VALUES(?,?,?,?,?,?,?,?)""", (workflow, trigger, time.time() if now is None else now, result,
        matches, notice, "queued" if notice is not None else None, "queued" if telegram else None)).lastrowid
    db.execute("""DELETE FROM workflow_runs WHERE id <=
        (SELECT id FROM workflow_runs ORDER BY id DESC LIMIT 1 OFFSET 200)""")
    return ident


def for_index(db, result, count, failed=0, now=None):
    workflow_recipes.event(db, "files_added" if result=="queued" else "index_finished", time.time() if now is None else now)
    if not db.execute("SELECT enabled FROM index_workflow WHERE id=1").fetchone()[0]:
        return
    # Keep file events and counts in Workflows. Only completion warrants a Mac alert.
    notice = None
    if result == "finished":
        notice = db.execute("INSERT INTO index_notices(kind,count,failed) VALUES(?,?,?)",
                            (result, count, failed)).lastrowid
    record(db, "index", "event", result, count, notice, now=now)


def index_control(catalog, enabled):
    with closing(catalog.connect()) as db, db:
        db.execute("BEGIN IMMEDIATE")
        changed = db.execute("UPDATE index_workflow SET enabled=? WHERE id=1 AND enabled!=?", (enabled, enabled)).rowcount
        custom_events = db.execute("""SELECT 1 FROM workflow_recipes WHERE json_extract(plan,'$.enabled')=1
            AND json_extract(plan,'$.trigger') IN ('files_added','index_finished') LIMIT 1""").fetchone()
        if changed and not custom_events:
            db.execute("UPDATE index_notice_state SET added=0,dirty=0")
        if not enabled:
            db.execute("""UPDATE workflow_runs SET macos='cancelled' WHERE macos='queued' AND
                         notice IN (SELECT id FROM index_notices WHERE kind IN ('queued','finished'))""")
            db.execute("DELETE FROM index_notices WHERE kind IN ('queued','finished')")
    catalog.notices.wake.set()


def control(catalog, mail, action="status", minutes=None):
    if action in ("index_on", "index_off"):
        index_control(catalog, action == "index_on")
    elif action != "status":
        mail.control(action, minutes=minutes)

    with closing(catalog.connect()) as db:
        index = bool(db.execute("SELECT enabled FROM index_workflow WHERE id=1").fetchone()[0])
        query = """SELECT r.id,workflow,trigger,finished,result,matches,
            macos,telegram,telegram_receipt AS telegramReceipt,p.title,COALESCE(p.archived,0) AS archived,
            p.run IS NOT NULL AS hasAnswer FROM workflow_runs r LEFT JOIN workflow_prompt_results p ON p.run=r.id
            WHERE COALESCE(p.archived,0)=? ORDER BY r.id DESC LIMIT 30"""
        runs = [dict(row) for row in db.execute(query, (0,))]
        archived = [dict(row) for row in db.execute(query, (1,))]
    return {"mail": mail.control("status"), "index": index, "runs": runs, "archivedRuns": archived,
            "recipes": workflow_recipes.list_recipes(catalog)}
