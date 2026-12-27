"""Run eight generated messages through the real mail workflow. Uses a temporary index and outbox."""
import argparse
from contextlib import closing
from email.utils import formatdate
import json
import os
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
import time
from unittest.mock import patch

from launcher_files import Catalog
import workflows

CASES = [
    ("Next interview", "Please confirm Tuesday at 10 for your final interview.", True),
    ("Weekly photography roundup", "Here are this week's most popular landscape pictures.", False),
    ("Дайджест книг", "Подборка популярных романов за неделю. Вы подписаны на нашу рассылку.", False),
    ("Нужно согласование сегодня", "Анна, проверь договор и подтверди его до 17 часов сегодня.", True),
    ("Summer sale", "An offer for all our newsletter subscribers: 20 percent off all sandals.", False),
    ("Новости музея", "Еженедельная подборка новых выставок. Отписаться от дайджеста.", False),
    ("Invoice payment failed", "We could not process payment on your account. Please update the card to avoid losing service.", True),
    ("Перенос собеседования", "Ваше собеседование перенесено. Подтвердите новое время в четверг.", True),
]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--engine",choices=["gguf","studio"],default="gguf")
    args = parser.parse_args()
    if args.engine=="gguf" and not os.environ.get("WHISPERPUNK_ENGINE_SOCKET"):
        os.environ["WHISPERPUNK_ENGINE_SOCKET"]=str(Path.home()/"Library/Application Support/com.antonvice.murmur/EngineBridge/quick.sock")
    with TemporaryDirectory(prefix="whisperpunk-mail-check-") as work:
        root=Path(work)
        folder=root/"files"
        folder.mkdir()
        catalog=Catalog(root/"index",[folder])
        source=root/"mail.sqlite"
        with closing(sqlite3.connect(source)) as db:
            db.executescript("CREATE TABLE documents(source TEXT PRIMARY KEY); CREATE TABLE chunks(source,text,metadata)")
        receipts=[]
        choose=workflows.classify_local if args.engine=="gguf" else workflows.classify
        def measured(messages):
            started=time.monotonic()
            result=choose(messages)
            receipts.append((set(result),round(time.monotonic()-started,3)))
            return result
        def unexpected(*_):
            raise AssertionError("The synthetic fixture attempted a delivery.")
        flow=workflows.MailWorkflow(catalog,source,decide=measured,notify=unexpected,is_away=lambda:False)
        flow.control("engine_"+args.engine,now=10)
        flow.control("enable",now=10)
        with closing(sqlite3.connect(source)) as db,db:
            for i,(subject,body,_) in enumerate(CASES):
                key="gmail:fixture-"+str(i)
                text="Subject: "+subject+"\nDate: "+formatdate(20+i,usegmt=True)+"\n\n"+body
                db.execute("INSERT INTO documents VALUES(?)",(key,))
                db.execute("INSERT INTO chunks VALUES(?,?,?)",(key,text,'{"offset":0}'))
        flow.control("run",now=100)
        batch_size=2 if args.engine=="gguf" else 8
        with patch.object(workflows,"classify_local",measured):
            for offset in range(0,len(CASES),batch_size):
                flow.tick(100+offset*3)
                assert len(receipts)==offset//batch_size+1, flow.control("status")
                got,elapsed=receipts[-1]
                expected={i for i,(_,_,important) in enumerate(CASES[offset:offset+batch_size]) if important}
                print(json.dumps({"engine":args.engine,"first_message":offset,"seconds":elapsed,
                                  "selected":sorted(got),"expected":sorted(expected)}),flush=True)
                assert got==expected, "Unexpected importance classification"
        with closing(catalog.connect()) as db:
            assert db.execute("SELECT cursor FROM mail_workflow").fetchone()[0]==len(CASES)
            assert db.execute("SELECT SUM(matches) FROM workflow_runs").fetchone()[0]==sum(c[2] for c in CASES)
            assert db.execute("SELECT COUNT(*) FROM mail_telegram").fetchone()[0]==0
        print("Verified eight English/Russian messages, persisted cursor, exact priorities and local-only test outbox.")


if __name__=="__main__":
    main()
