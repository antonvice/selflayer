"""Durable index notifications. Only the catalogue writer sends to the parent app."""
from contextlib import closing
import sqlite3
import threading
import time
import workflow_runs


class IndexNotices:
    QUIET = 10
    MAX_BATCH = 120

    def __init__(self):
        self.wake = threading.Event()

    @staticmethod
    def install(db):
        workflow_runs.install(db)
        if db.execute("SELECT 1 FROM sqlite_master WHERE name='index_notice_state'").fetchone():
            if not any(r[1]=="detail" for r in db.execute("PRAGMA table_info(index_notices)")):
                db.execute("ALTER TABLE index_notices ADD COLUMN detail TEXT NOT NULL DEFAULT ''")
            return
        db.execute("""CREATE TABLE index_notice_state(singleton INTEGER PRIMARY KEY CHECK(singleton=1),
            baseline INTEGER, dirty INTEGER, added INTEGER, first_add REAL, last_add REAL)""")
        db.execute("""INSERT INTO index_notice_state SELECT 1,0,
            EXISTS(SELECT 1 FROM files WHERE state='pending'),0,0,0""")
        db.execute("""CREATE TABLE index_notices(id INTEGER PRIMARY KEY AUTOINCREMENT,
            kind TEXT NOT NULL, count INTEGER NOT NULL, failed INTEGER NOT NULL DEFAULT 0, detail TEXT NOT NULL DEFAULT '')""")
        for name, change in [('insert','INSERT'), ('update','UPDATE OF state')]:
            db.execute(f"""CREATE TRIGGER notice_pending_{name} AFTER {change} ON files
                WHEN new.state='pending' BEGIN UPDATE index_notice_state SET dirty=1 WHERE dirty=0; END""")

    def added(self, db, live):
        # Called only on a genuinely new, eligible path, in its insertion transaction.
        # Discovery establishes the baseline first. A live create is new even during that scan.
        now = time.time()
        row = db.execute("""UPDATE index_notice_state SET added=added+1,
            first_add=CASE WHEN added=0 THEN ? ELSE first_add END,last_add=?
            WHERE (baseline=1 OR ?) AND ((SELECT enabled FROM index_workflow WHERE id=1) OR EXISTS (SELECT 1 FROM workflow_recipes WHERE json_extract(plan,'$.enabled')=1 AND json_extract(plan,'$.trigger')='files_added')) RETURNING added""", (now,now,live)).fetchone()
        if row and row[0] == 1:
            self.wake.set()

    def finished(self, db):
        # The embedding worker calls this after publishing its last search segment.
        if not db.execute("SELECT 1 FROM index_notice_state WHERE baseline=1 AND dirty=1 AND added=0").fetchone():
            return
        with db:
            changed = db.execute("""UPDATE index_notice_state SET dirty=0 WHERE baseline=1 AND dirty=1 AND added=0
                AND NOT EXISTS(SELECT 1 FROM file_counts WHERE state='pending' AND n>0)""").rowcount
            if changed:
                counts = dict(db.execute("SELECT state,n FROM file_counts"))
                indexed = counts.get("ready",0) + counts.get("metadata",0)
                failed = counts.get("failed",0)
                if indexed or failed:
                    workflow_runs.for_index(db, "finished", indexed, failed)
                    self.wake.set()

    def next(self, db, now):
        # A wake may precede the originating transaction's commit. Take its snapshot after it commits.
        with db:
            db.execute("BEGIN IMMEDIATE")
            added, first, last = db.execute("SELECT added,first_add,last_add FROM index_notice_state").fetchone()
            wait = max(0,min(last+self.QUIET,first+self.MAX_BATCH)-now) if added else None
            if added and wait == 0:
                workflow_runs.for_index(db, "queued", added, now=now)
                db.execute("UPDATE index_notice_state SET added=0")
                wait = None
            # Retire undelivered new-file alerts from prior builds without dropping other notices.
            if db.execute("SELECT 1 FROM index_notices WHERE kind='queued' LIMIT 1").fetchone():
                db.execute("""UPDATE workflow_runs SET macos='cancelled' WHERE macos='queued' AND
                              notice IN (SELECT id FROM index_notices WHERE kind='queued')""")
                db.execute("DELETE FROM index_notices WHERE kind='queued'")
            row = db.execute("SELECT id,kind,count,failed,detail FROM index_notices ORDER BY id LIMIT 1").fetchone()
        notice = dict(row) if row else None
        if notice and not notice["detail"]:
            del notice["detail"]
        return notice, wait

    def acknowledge(self, db, ident, outcome="unreported"):
        if outcome not in ("accepted", "disabled", "unreported"):
            raise ValueError("Unknown notification result")
        with db:
            db.execute("UPDATE workflow_runs SET macos=? WHERE notice=? AND macos IN ('queued','cancelled')", (outcome, ident))
            db.execute("DELETE FROM index_notices WHERE id=?", (ident,))
        self.wake.set()

    def run(self, connect, send):
        last_id, retry_at = None, 0
        with closing(connect()) as db:
            while True:
                self.wake.clear()
                try:
                    notice, wait = self.next(db,time.time())
                    if notice:
                        now = time.monotonic()
                        if notice["id"] != last_id or now >= retry_at:
                            send(notice)
                            last_id, retry_at = notice["id"], now+60
                        retry = max(0,retry_at-now)
                        wait = retry if wait is None else min(wait,retry)
                except sqlite3.OperationalError:
                    wait = 5
                # A second app build can also add a path via Spotlight in this shared catalogue.
                self.wake.wait(60 if wait is None else min(wait,60))
