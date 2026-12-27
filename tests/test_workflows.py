from contextlib import closing
from email.utils import formatdate
from pathlib import Path
import sqlite3
import sys
import tempfile
import unittest
import json
import socket
import threading
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from launcher_files import Catalog
import workflow_runs
from workflows import EngineBusy, MailWorkflow, classify_local, indexes


class WorkflowTests(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        root = Path(work.name).resolve()
        self.folder = root / "files"
        self.folder.mkdir()
        self.cat = Catalog(root/"catalog", [self.folder])
        self.source = root/"mail.sqlite"
        with closing(sqlite3.connect(self.source)) as db:
            db.executescript("CREATE TABLE documents(source TEXT PRIMARY KEY); CREATE TABLE chunks(source,text,metadata);")
        self.flow = MailWorkflow(self.cat, self.source, decide=lambda _: {0}, is_away=lambda: True,
                                 notify=lambda *_: 81)
        self.assertEqual(self.flow.control("status")["engine"], "gguf")
        self.flow.control("engine_studio")  # Use the injected classifier in offline fixtures.

    def mail(self, received):
        with closing(sqlite3.connect(self.source)) as db, db:
            key = "gmail:"+str(received)
            db.execute("INSERT INTO documents VALUES(?)",(key,))
            text = "Subject: Private subject\nDate: "+formatdate(received,usegmt=True)+"\n\nPrivate message."
            db.execute("INSERT INTO chunks VALUES(?,?,?)",(key,text,'{"offset":0}'))

    def view(self):
        return workflow_runs.control(self.cat,self.flow)

    def test_selected_app_engine_yields_and_resumes_the_same_mail(self):
        self.assertEqual(self.view()["mail"]["engine"],"studio")
        self.flow.control("engine_gguf",now=5)
        self.flow.control("enable",now=10)
        for t in [25,26,27]:
            self.mail(t)
        self.flow.control("run",now=30)
        with patch("workflows.classify_local",side_effect=[EngineBusy(),{1},set()]) as local:
            self.assertEqual(self.flow.tick(30),15)
            self.assertEqual(self.view()["mail"]["status"],"Waiting for the local engine")
            self.assertEqual(self.view()["runs"],[])
            self.flow.tick(45)
            self.flow.tick(48)
            batches=[call.args[0] for call in local.call_args_list]
        self.assertEqual([len(batch) for batch in batches],[2,2,1])
        self.assertEqual(batches[0],batches[1])
        self.assertEqual([(r["trigger"],r["result"]) for r in self.view()["runs"]],
                         [("backlog","quiet"),("manual","important")])
        self.assertEqual(MailWorkflow(self.cat,self.source).control("status")["engine"],"gguf")

    def test_switching_engine_in_flight_discards_old_result(self):
        self.flow.control("enable",now=10)
        self.mail(15)
        self.flow.control("engine_gguf",now=19)
        self.flow.control("run",now=20)
        def switch(_):
            self.flow.control("engine_studio",now=21)
            return {0}
        with patch("workflows.classify_local",side_effect=switch):
            self.flow.tick(20)
        self.assertEqual(self.view()["runs"],[])
        self.flow.tick(22)
        self.assertEqual(self.view()["runs"][0]["matches"],1)

    def test_rejects_invalid_classification_and_empty_local_batch(self):
        for value in [None,{},[True],[-1],[2],[0,0]]:
            with self.assertRaises(ValueError):
                indexes(value,2)
        self.assertEqual(indexes([1,0],2),{0,1})
        for messages in [[],[" "],["a","b","c"],["я"*1601]]:
            with self.assertRaises(ValueError):
                classify_local(messages,address="/unused")

    def test_stale_mail_uses_import_timestamp_when_marker_was_copied_today(self):
        marker=self.source.parent/"gmail-sync-status.json"
        marker.write_text(json.dumps({"updated":20,"finished":True}))
        self.flow.control("enable",now=10)
        self.flow.tick(30_000)
        state=self.view()
        self.assertEqual(state["mail"]["indexUpdated"],20)
        self.assertEqual(state["runs"][0]["result"],"stale")
        marker.write_text("{}")  # Older importers only wrote the marker.
        self.assertEqual(self.view()["mail"]["indexUpdated"],marker.stat().st_mtime)

    def test_private_socket_reports_pressure_and_sends_only_mail_data(self):
        messages=["Subject: Example\n\nCan you review this?"]
        address=self.source.with_suffix(".sock")
        requests=[]
        with socket.socket(socket.AF_UNIX) as server:
            server.bind(str(address))
            server.listen()
            def answer():
                client,_=server.accept()
                with client, client.makefile("rb") as payload:
                    requests.append(json.loads(payload.read()))
                    client.sendall(b'{"version":1,"error":"pressure"}')
            worker=threading.Thread(target=answer,daemon=True)
            worker.start()
            with self.assertRaisesRegex(EngineBusy,"memory or cooling"):
                classify_local(messages,address=address)
            worker.join(timeout=3)
            self.assertFalse(worker.is_alive())
        self.assertEqual(requests,[{"version":1,"mail":messages}])

    def test_studio_mail_reply_advances_cursor_and_ends_retry_loop(self):
        self.flow.control("engine_gguf", now=5)
        self.flow.control("enable", now=10)
        self.mail(20)
        self.flow.control("run", now=30)
        with patch.dict("os.environ", WHISPERPUNK_ENGINE_SOCKET="/unused"), patch("workflows.socket.socket") as client:
            stream = client.return_value.__enter__.return_value.makefile.return_value.__enter__.return_value
            stream.read.return_value = b'{"version":1,"model":"unsloth/Qwen3.5-4B-GGUF","important":[]}'
            self.flow.tick(30)
            self.assertEqual(self.view()["runs"][0]["result"], "quiet")
            self.flow.tick(331)
            self.flow.tick(3631)
            stream.read.assert_called_once()
            stream.read.return_value = b'{"version":1,"model":"unexpected","important":[]}'
            with self.assertRaises(RuntimeError):
                classify_local(["test"], address="/unused")

    def test_schedule_overdue_manual_retry_and_channel_receipts(self):
        self.assertEqual(self.view()["mail"]["minutes"],60)
        self.flow.control("enable",now=10)
        with self.assertRaises(ValueError):
            self.flow.control("interval",now=10,minutes=2)
        self.flow.control("interval",now=10,minutes=5)
        self.assertEqual(self.view()["mail"]["due"],310)
        self.mail(25)
        with patch("workflows.owner_config",return_value=(None,None)):
            self.flow.control("away_on",now=26)
        self.flow.tick(307)
        self.assertFalse(self.view()["runs"])
        self.flow.tick(1000)  # Wake after several intervals, perform one check.
        self.flow.tick(1001)
        self.assertEqual(self.view()["mail"]["due"],1300)
        run, = self.view()["runs"]
        self.assertEqual((run["trigger"],run["result"],run["matches"],run["macos"],run["telegram"]),
                         ("schedule","important",1,"queued","queued"))
        self.assertNotIn("Private",str(run))
        with closing(self.cat.connect()) as db:
            notice,_ = self.cat.notices.next(db,1001)
            self.cat.notices.acknowledge(db,notice["id"],"disabled")
        self.flow.deliver(1002)
        self.flow.deliver(1003)
        run, = self.view()["runs"]
        self.assertEqual((run["macos"],run["telegram"],run["telegramReceipt"]),("disabled","delivered",81))
        self.flow.control("run",now=1010)
        self.flow.tick(1010)
        self.assertEqual((self.view()["runs"][0]["trigger"],self.view()["runs"][0]["result"]),("manual","quiet"))
        self.source.rename(self.source.with_suffix(".offline"))
        self.flow.tick(1310)
        self.assertEqual(self.view()["runs"][0]["result"],"retrying")
        self.source.with_suffix(".offline").rename(self.source)
        self.flow.tick(1610)
        reopened=MailWorkflow(self.cat,self.source)
        runs=workflow_runs.control(self.cat,reopened)["runs"]
        self.assertEqual([r["trigger"] for r in runs],["retry","schedule","manual","schedule"])
        self.assertEqual(runs[0]["result"],"quiet")

    def test_stale_new_file_notice_is_retired_without_blocking_completion(self):
        workflow_runs.index_control(self.cat, True)
        with closing(self.cat.connect()) as db:
            with db:
                old=db.execute("INSERT INTO index_notices(kind,count) VALUES('queued',7)").lastrowid
                workflow_runs.record(db,"index","event","queued",7,old)
                workflow_runs.for_index(db,"finished",11)
            event,_=self.cat.notices.next(db,100)
            self.assertEqual(event["kind"],"finished")
            self.assertEqual(db.execute("SELECT macos FROM workflow_runs WHERE notice=?", (old,)).fetchone()[0],"cancelled")
            self.cat.notices.acknowledge(db,event["id"],"accepted")
            self.assertEqual(self.cat.notices.next(db,110),(None,None))

    def test_index_is_silent_by_default_across_rewrites_and_restart(self):
        self.cat.scan()
        path = self.folder / "live.json"
        for i in range(3):
            path.write_text(" " * i + "{}")
            self.cat.changed({(1, str(path))})
            with closing(self.cat.connect()) as db:
                with db:
                    self.assertEqual(db.execute("UPDATE files SET state='ready' WHERE state='pending'").rowcount, 1)
                self.cat.notices.finished(db)
                self.assertEqual(self.cat.notices.next(db, float("inf")), (None, None))
            self.cat = Catalog(self.cat.store, [self.folder])
        self.assertFalse(self.view()["index"])
        self.assertEqual(self.view()["runs"], [])

    def test_index_events_respect_disable_restart_and_native_ack(self):
        workflow_runs.index_control(self.cat, True)
        self.cat.scan()
        def add(name, now):
            file = self.folder/name
            file.write_text("fixture")
            with patch("launcher_notices.time.time",return_value=now):
                self.cat.changed({(1,str(file))})
            with closing(self.cat.connect()) as db:
                event,_=self.cat.notices.next(db,now+20)
                return event
        self.assertIsNone(add("a.txt",20))
        workflow_runs.control(self.cat,self.flow,"index_off")
        self.assertIsNone(self.view()["runs"][0]["macos"])
        self.assertIsNone(add("b.txt",50))
        self.assertFalse(self.view()["index"])
        workflow_runs.control(self.cat,self.flow,"index_on")
        self.assertIsNone(add("c.md",100))
        with closing(self.cat.connect()) as db:
            self.assertEqual(self.cat.notices.next(db,200),(None,None))
            with db:
                db.execute("UPDATE files SET state='ready'")
            self.cat.notices.finished(db)
            done,_=self.cat.notices.next(db,210)
            self.assertEqual(done["kind"],"finished")
            self.cat.notices.acknowledge(db,done["id"],"accepted")
        rows=self.view()["runs"]
        self.assertEqual([(r["result"],r["macos"]) for r in rows],
                         [("finished","accepted"),("queued",None),("queued",None)])
        self.assertTrue(all(r["trigger"]=="event" for r in rows))
        self.assertEqual(rows[0]["matches"],3)

    def test_crash_during_check_retries_once_and_preserves_uncertain_delivery(self):
        self.flow.control("enable", now=10)
        with closing(self.cat.connect()) as db, db:
            db.execute("UPDATE mail_workflow SET status='Checking',due=9999")
            db.execute("INSERT INTO mail_telegram VALUES(15,'fixture','sending',42,NULL)")
            workflow_runs.record(db,"mail","schedule","important",1,15,True,21)
        self.flow.recover()
        self.assertEqual(self.view()["mail"]["due"],0)
        self.assertEqual(self.view()["runs"][0]["telegram"],"unconfirmed")
        self.flow.tick(50)
        self.flow.tick(51)
        self.assertEqual([(r["trigger"],r["result"]) for r in self.view()["runs"]],
                         [("retry","quiet"),("schedule","important")])
        with closing(self.cat.connect()) as db:
            self.assertEqual(tuple(db.execute("SELECT state,body FROM mail_telegram").fetchone()),("unconfirmed",""))

    def test_bounded_history_is_independent_of_outbox(self):
        with closing(self.cat.connect()) as db, db:
            for i in range(215):
                workflow_runs.record(db,"mail","manual","quiet",now=i)
            self.assertEqual(db.execute("SELECT count(*) FROM workflow_runs").fetchone()[0],200)
        self.assertEqual(len(self.view()["runs"]),30)
        self.assertEqual(self.view()["runs"][0]["finished"],214)
