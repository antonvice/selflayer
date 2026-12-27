import importlib.util
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from contextlib import closing

sys.path.insert(0, str(Path(__file__).resolve().parents[1]/"scripts"))
from launcher_files import Catalog
from launcher_embeddings import Embeddings, offsets
from workflow_runs import index_control


class FileSearchTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        scratch = Path(temp.name).resolve()
        self.root = scratch/"home"
        self.root.mkdir()
        self.cat = Catalog(scratch/"index", [self.root])

    def test_stage_indexed_files_as_bounded_local_snapshots(self):
        from launcher_worker import attachments
        from zipfile import ZipFile
        (self.root / "alpha.md").write_text("Метка ALPHA-73")
        (self.root / "long.rs").write_text("я" * 2500)
        (self.root / "skip.zip").write_bytes(b"never unpack")
        with ZipFile(self.root / "outline.docx", "w") as doc:
            doc.writestr("word/document.xml", "<doc><p>Important heading</p></doc>")
        self.cat.scan()
        def ident(name):
            return next(r["id"] for r in self.cat.lexical(name, 10) if r["name"] == name)
        a, b, c = (ident(n) for n in ("alpha.md","long.rs","outline.docx"))
        selected = attachments(self.cat,[b,a,c])
        self.assertEqual([f["id"] for f in selected], [b,a,c])
        self.assertTrue(selected[0]["excerpt"])
        self.assertLessEqual(len(selected[0]["text"].encode()),3000)
        self.assertEqual(selected[1],{"id":a,"name":"alpha.md","text":"Метка ALPHA-73","excerpt":False})
        self.assertIn("Important heading",selected[2]["text"])
        self.assertTrue(selected[2]["excerpt"])
        with self.assertRaises(ValueError): attachments(self.cat,[a,ident("skip.zip")])
        with self.assertRaises(ValueError): attachments(self.cat,[a,a])
        (self.root / "alpha.md").unlink()
        with self.assertRaises(ValueError): attachments(self.cat,[a])

    def test_rank_limits_mutation_and_restart(self):
        for i in range(55):
            (self.root/f"Sample Code {i:02}.py").write_text("blue")
        target = self.root/"Sample Code.py"
        target.write_text("green")
        self.cat.scan()
        rows = self.cat.lexical("Sample Code.py",10)
        self.assertEqual((rows[0]["path"],len(rows)), (str(target),10))
        self.assertEqual(len(self.cat.lexical("Sample Code",50)),50)
        ident = rows[0]["id"]
        self.assertEqual(self.cat.resolve_id(ident),str(target))
        self.cat.scan()
        self.assertEqual(self.cat.resolve_id(ident),str(target))
        target.write_text("different content")
        self.cat.scan()
        with self.assertRaises(ValueError): self.cat.resolve_id(ident)
        self.assertEqual(self.cat.lexical("Sample Code.py",10)[0]["path"],str(target))
        target.unlink()
        self.assertNotIn(str(target), [r["path"] for r in self.cat.lexical("Sample Code.py",10)])
        resumed=Catalog(self.cat.store,[self.root])
        self.assertEqual(len(resumed.lexical("Sample Code",50)),50)
        self.assertEqual(resumed.lexical('(" OR *)',10),[])

    def test_scope_symlink_and_unicode(self):
        hidden=self.root/".hidden";hidden.write_text("private")
        (self.root/"credentials.json").write_text("{}")
        external=self.root.parent/"outside";external.write_text("private")
        link=self.root/"outside.txt";link.symlink_to(external)
        target=self.root/"Привет Мир.txt";target.write_text("Привет")
        self.cat.scan()
        self.assertEqual(self.cat.lexical("прив",10)[0]["name"],target.name)
        self.assertEqual(self.cat.lexical("outside",10),[])
        self.assertEqual(self.cat.lexical("credentials",10),[])
        self.assertFalse(self.cat.live(link))
        self.assertEqual(offsets(15,8,3),[0,7])
        self.assertEqual(offsets(3600,8,3),[0,1796,3592])

    def test_a_desktop_prompt_does_not_hold_up_documents(self):
        import threading
        import time
        from unittest.mock import patch
        desktop = self.root/"Desktop"
        docs = self.root/"Documents"
        desktop.mkdir()
        docs.mkdir()
        (docs/"available.txt").write_text("already accessible")
        blocked, release = threading.Event(), threading.Event()
        original = os.scandir
        def scandir(path):
            if Path(path)==desktop:
                blocked.set()
                release.wait(5)
            return original(path)
        with patch.dict(os.environ,{"HOME":str(self.root)}), patch("launcher_files.os.scandir",scandir):
            scan=threading.Thread(target=self.cat.scan)
            scan.start()
            try:
                self.assertTrue(blocked.wait(2))
                deadline=time.monotonic()+2
                while not self.cat.lexical("available",10) and time.monotonic()<deadline:
                    time.sleep(.03)
                self.assertEqual(len(self.cat.lexical("available",10)),1)
            finally:
                release.set()
                scan.join(3)

    def test_worker_exits_if_folder_permission_is_unanswered(self):
        import subprocess
        script = """
import os,sys,threading
from pathlib import Path
sys.path.insert(0,sys.argv.pop(1))
import launcher_worker
launcher_worker.ROOT=Path(sys.argv[1])
original=os.scandir
def waiting(path):
    if str(path)==sys.argv[2]:
        Path(sys.argv[1],"waiting").touch()
        threading.Event().wait()
    return original(path)
os.scandir=waiting
launcher_worker.main()
"""
        child=subprocess.Popen([sys.executable,"-B","-c",script,str(Path(__file__).resolve().parents[1]/"scripts"),
                                str(self.cat.store),str(self.root)],stdin=subprocess.PIPE,stdout=subprocess.PIPE)
        try:
            import time
            deadline=time.monotonic()+5
            while not (self.cat.store/"waiting").exists() and time.monotonic()<deadline:
                time.sleep(.02)
            self.assertTrue((self.cat.store/"waiting").exists())
            child.stdin.write(b'{"id":1,"op":"lexical","query":"sample","limit":10}\n')
            child.stdin.flush()
            self.assertEqual(json.loads(child.stdout.readline())["value"]["rows"],[])
            child.stdin.close()
            self.assertEqual(child.wait(timeout=2),0)
        finally:
            child.kill()
            child.wait()
            child.stdout.close()
            if not child.stdin.closed: child.stdin.close()

    def test_progress_migrates_existing_rows_and_tracks_changes(self):
        for n in ("a.txt","b.txt","bundle.bin"):
            (self.root/n).write_text("test")
        self.cat.scan()
        with closing(self.cat.connect()) as db,db:
            for name in ("files_added","files_changed","files_removed"):
                db.execute("DROP TRIGGER "+name)
            db.execute("DROP TABLE file_counts")
        cat=Catalog(self.cat.store,[self.root])
        self.assertEqual(cat.counts(),{"name":1,"pending":2})
        with closing(cat.connect()) as db,db:
            db.execute("UPDATE files SET state='ready' WHERE name='a.txt'")
            db.execute("DELETE FROM files WHERE name='b.txt'")
        self.assertEqual(cat.counts(),{"name":1,"pending":0,"ready":1})

    def test_archives_use_only_filesystem_metadata(self):
        from unittest.mock import patch
        from launcher_embeddings import inputs
        from zipfile import ZipFile
        folder = self.root/"Orchard"
        folder.mkdir()
        archive = folder/"ClientKit.ZIP"
        with ZipFile(archive,"w") as output:
            output.writestr("private-member.txt","words from inside the archive")
        tar = folder/"Backup.tar.gz"
        tar.write_bytes(b"any bytes")
        with patch.object(Path,"open",side_effect=AssertionError("opened archive content")), \
             patch("launcher_embeddings.ZipFile",side_effect=AssertionError("opened ZIP catalog")):
            self.cat.scan()
            rows = self.cat.lexical("orchard archive",10)
            self.assertEqual({r["name"] for r in rows},{archive.name,tar.name})
            for path in (archive,tar):
                samples = list(inputs(path,"archive"))
                self.assertEqual(len(samples),1)
                text,preview = samples[0]
                self.assertIn("Orchard",text)
                self.assertIn("archive",preview)
                self.assertIn(str(path.stat().st_size),preview)
                self.assertNotIn("private-member",text)
            self.assertFalse(self.cat.lexical("private-member",10))

    def test_policy_upgrade_retains_ids_and_removes_generated_content_from_the_queue(self):
        from launcher_files import MAX_DOCUMENT_BYTES, MAX_TEXT_BYTES, kind
        for name in ("notes.zip","app.min.js","package-lock.json","code.py"):
            (self.root/name).write_text("example")
        self.cat.scan()
        with closing(self.cat.connect()) as db,db:
            archive = db.execute("SELECT id FROM files WHERE name='notes.zip'").fetchone()[0]
            generated = db.execute("SELECT id FROM files WHERE name='app.min.js'").fetchone()[0]
            db.execute("UPDATE files SET kind='file',state='name',preview='' WHERE id=?",(archive,))
            db.execute("UPDATE names SET words='notes' WHERE rowid=?",(archive,))
            db.execute("UPDATE files SET kind='text',state='ready' WHERE id=?",(generated,))
            db.execute("INSERT INTO parts(file_id,excerpt,vector) VALUES(?, 'old preview', x'01')",(generated,))
        self.cat.migrate_policy()
        self.assertEqual(self.cat.lexical("archive",1)[0]["id"],archive)
        with closing(self.cat.connect()) as db:
            self.assertEqual(db.execute("SELECT state FROM files WHERE id=?",(generated,)).fetchone()[0],"name")
            self.assertFalse(db.execute("SELECT 1 FROM parts WHERE file_id=?",(generated,)).fetchone())
            self.assertEqual(db.execute("PRAGMA user_version").fetchone()[0],2)
            self.assertEqual(db.execute("SELECT state FROM files WHERE name='code.py'").fetchone()[0],"pending")
        self.cat.migrate_policy()
        self.cat.scan()
        self.assertEqual(self.cat.resolve_id(archive),str(self.root/"notes.zip"))
        self.assertEqual(kind(Path("large.json"),MAX_TEXT_BYTES+1),"file")
        self.assertEqual(kind(Path("large.pdf"),MAX_DOCUMENT_BYTES+1),"file")
        self.assertEqual(kind(Path("large.jpg"),MAX_DOCUMENT_BYTES+1),"file")
        self.assertEqual(kind(Path("movie.mp4"),2**32),"video")

    def test_interactive_indexing_continues_but_yields_to_dictation_and_search(self):
        import threading
        from unittest.mock import patch
        from launcher_jobs import batch_rest
        vec=Embeddings(self.cat,self.root)
        proceed=threading.Event()
        with patch("launcher_embeddings.user_active",return_value=True):
            self.assertTrue(vec.wait_for_background())
            self.assertEqual(vec.phase,"background")
            vec.paused.set()
            t=threading.Thread(target=lambda:(vec.wait_for_background(),proceed.set()))
            t.start()
            try:
                self.assertFalse(proceed.wait(.1))
                self.assertEqual(vec.phase,"dictation")
                vec.querying.set()
                vec.paused.clear()
                self.assertFalse(proceed.wait(.45))
                self.assertEqual(vec.phase,"search")
            finally:
                vec.paused.clear();vec.querying.clear()
                t.join(2)
        self.assertTrue(proceed.is_set())
        with patch("launcher_embeddings.user_active",return_value=False):
            self.assertFalse(vec.wait_for_background())
        self.assertEqual(vec.phase,"indexing")
        self.assertGreater(batch_rest(.3,True),6*batch_rest(.3,False))

    def test_content_index_retries_a_busy_database_without_losing_pending_work(self):
        from contextlib import redirect_stderr
        from io import StringIO
        from unittest.mock import patch

        class Finished(BaseException):
            pass

        (self.root / "queued.txt").write_text("This should stay queued while SQLite is busy.")
        self.cat.scan()
        engine = Embeddings(self.cat, self.root / "model")
        engine.model = "test"
        connect = self.cat.connect

        def no_busy_timeout():
            db = connect()
            db.execute("PRAGMA busy_timeout=0")
            return db

        def index_file(row, background):
            with closing(self.cat.connect()) as db, db:
                db.execute("BEGIN IMMEDIATE")
                db.execute("UPDATE files SET state='ready' WHERE id=?", (row["id"],))

        with closing(connect()) as writer:
            writer.execute("BEGIN IMMEDIATE")

            def after_wait(_seconds):
                if engine.phase == "retrying":
                    self.assertEqual(self.cat.counts().get("pending"), 1)
                    self.assertEqual(self.cat.counts().get("failed", 0), 0)
                    writer.rollback()
                else:
                    raise Finished

            log = StringIO()
            with patch.object(self.cat, "connect", no_busy_timeout), \
                 patch.object(engine, "index_file", index_file), \
                 patch("launcher_embeddings.time.sleep", after_wait), redirect_stderr(log):
                with self.assertRaises(Finished):
                    engine.run()
            self.assertIn("SQLITE_BUSY; retrying", log.getvalue())
            self.assertEqual(engine.phase, "ready")
            self.assertEqual(self.cat.counts().get("ready"), 1)
            self.assertEqual(self.cat.counts().get("pending"), 0)

    def test_new_files_are_batched_once_and_completion_survives_restart(self):
        from unittest.mock import patch
        index_control(self.cat, True)
        old=self.root/"old.txt"
        old.write_text("baseline")
        self.cat.scan()
        with closing(self.cat.connect()) as db:
            notices=self.cat.notices
            self.assertEqual(notices.next(db,1000),(None,None))
            notices.finished(db)  # One baseline file is still pending.
            self.assertEqual(notices.next(db,1000),(None,None))
            folder=self.root/"Release"
            folder.mkdir()
            a,b=(folder/"a.txt",folder/"b.zip")
            a.write_text("new"); b.write_bytes(b"archive")
            (folder/"binary.bin").write_bytes(b"name only")
            with patch("launcher_notices.time.time",return_value=1000):
                self.cat.changed({(1,str(folder)),(1,str(a))})
                old.write_text("baseline edited")
                self.cat.changed({(2,str(old)),(2,str(a)),(1,str(b))})
            self.assertEqual(notices.next(db,1002),(None,8))
            with db:
                db.execute("UPDATE files SET state='ready' WHERE name IN ('old.txt','a.txt')")
                db.execute("UPDATE files SET state='failed' WHERE name='b.zip'")
            notices.finished(db)
            self.assertEqual(notices.next(db,1010),(None,None))
            run=db.execute("SELECT result,matches,notice,macos FROM workflow_runs WHERE workflow='index'").fetchone()
            self.assertEqual(tuple(run),("queued",2,None,None))
            notices.finished(db)
            resumed=Catalog(self.cat.store,[self.root]).notices
            done=resumed.next(db,1100)[0]
            self.assertEqual((done["kind"],done["count"],done["failed"]),("finished",2,1))
            resumed.acknowledge(db,done["id"])
            self.cat.scan();resumed.finished(db)
            self.assertEqual(resumed.next(db,1200),(None,None))

    def test_rescan_catches_offline_additions_and_concurrent_discovery_counts_once(self):
        from concurrent.futures import ThreadPoolExecutor
        from threading import Barrier
        index_control(self.cat, True)
        self.cat.scan()
        path=self.root/"Activity Monitor.txt";path.write_text("fixture")
        gate=Barrier(2)
        def discover(recent):
            with closing(self.cat.connect()) as db, db:
                gate.wait(3)
                self.cat.record(db,path,path.stat(),recent)
        with ThreadPoolExecutor(2) as pool:
            list(pool.map(discover,[True,False]))
        extra=self.root/"added while offline.txt";extra.write_text("also queued")
        resumed=Catalog(self.cat.store,[self.root]);resumed.scan()
        with closing(resumed.connect()) as db:
            self.assertEqual(resumed.notices.next(db,float("inf")),(None,None))
            run=db.execute("SELECT result,matches,notice FROM workflow_runs WHERE workflow='index'").fetchone()
            self.assertEqual(tuple(run),("queued",2,None))

    def test_empty_and_unfinished_scans_do_not_notify(self):
        index_control(self.cat, True)
        with closing(self.cat.connect()) as db:
            self.cat.scan();self.cat.notices.finished(db)
            self.assertIsNone(self.cat.notices.next(db,0)[0])
            with db:
                db.execute("UPDATE index_notice_state SET dirty=1,baseline=0")
                db.execute("INSERT INTO file_counts(state,n) VALUES('ready',3)")
            self.cat.notices.finished(db)
            self.assertIsNone(self.cat.notices.next(db,0)[0])

    def test_watch_batch_prioritizes_fresh_files_and_reconciles_subtrees(self):
        home=self.root
        (home/"backlog.txt").write_text("old")
        self.cat.scan()
        folder=home/"my_file%"
        folder.mkdir()
        new=folder/"recent.txt"
        new.write_text("just created")
        self.cat.changed({(1,str(folder)),(1,str(new))})
        with closing(self.cat.connect()) as db,db:
            self.assertEqual(self.cat.next_pending(db)["path"],str(new))
            db.execute("UPDATE files SET state='ready' WHERE path=?",(str(new),))
            self.assertEqual(self.cat.next_pending(db)["name"],"backlog.txt")
        oldid=self.cat.lexical("recent",10)[0]["id"]
        moved=home/"renamed"
        folder.rename(moved)
        self.cat.changed({(3,str(folder)),(1,str(moved))})
        with self.assertRaises(ValueError):self.cat.resolve_id(oldid)
        self.assertEqual(self.cat.lexical("recent",10)[0]["path"],str(moved/new.name))
        (moved/new.name).unlink();moved.rmdir()
        self.cat.changed({(3,str(moved))})
        self.assertEqual(self.cat.lexical("recent",10),[])

    @unittest.skipUnless(importlib.util.find_spec("watchfiles"),"requires the file watcher runtime")
    def test_native_file_events_without_rescanning(self):
        import threading,time
        stop=threading.Event()
        watcher=threading.Thread(target=self.cat.watch,args=(stop,threading.Event()),daemon=True)
        watcher.start()
        def eventually(check):
            until=time.monotonic()+10
            while time.monotonic()<until:
                if check():return True
                time.sleep(.06)
            return False
        try:
            self.assertTrue(eventually(lambda:self.cat.watching))
            path=self.root/"freshnote.txt";path.write_text("new file")
            self.assertTrue(eventually(lambda:bool(self.cat.lexical("freshnote",10))))
            path.write_text("edited and saved")
            self.assertTrue(eventually(lambda:self.cat.lexical("freshnote",10)[0]["size"]==16))
            other=self.root/"renamednote.txt";path.rename(other)
            self.assertTrue(eventually(lambda:bool(self.cat.lexical("renamednote",10))))
            other.unlink()
            self.assertTrue(eventually(lambda:self.cat.counts().get("pending")==0))
            self.assertGreater(self.cat.revision,0)
        finally:
            stop.set();watcher.join(3)
        self.assertFalse(watcher.is_alive())

    def test_media_backfill_preserves_existing_hits_until_studio_commits_content(self):
        from unittest.mock import patch
        from launcher_media import MediaDeferred

        for name in ("old.png", "upgrade.wav", "notes.txt"):
            (self.root / name).write_bytes(b"sample")
        self.cat.scan()
        with closing(self.cat.connect()) as db, db:
            ids = dict(db.execute("SELECT name,id FROM files"))
            db.execute("UPDATE files SET state='ready' WHERE id=?", (ids["old.png"],))
            db.execute("UPDATE files SET state='metadata' WHERE id=?", (ids["upgrade.wav"],))
            for name in ("old.png", "upgrade.wav"):
                db.execute("INSERT INTO parts(file_id,excerpt,vector) VALUES (?,'saved',x'01')", (ids[name],))
        self.cat.migrate_policy()
        with closing(self.cat.connect()) as db:
            row = db.execute("SELECT * FROM files WHERE name='upgrade.wav'").fetchone()
            self.assertEqual(row["state"], "pending")
            self.assertEqual(self.cat.next_pending(db, skip_media=True)["name"], "notes.txt")
            self.assertEqual(db.execute("SELECT state FROM files WHERE name='old.png'").fetchone()[0], "ready")
        engine = Embeddings(self.cat, self.root / "model")
        part = {"type":"input_audio"}
        with patch("launcher_embeddings.media_samples", return_value=iter([(part,"0:00")])), \
             patch("launcher_embeddings.describe",side_effect=MediaDeferred("busy")), \
             patch.object(engine,"encode") as encode:
            with self.assertRaises(MediaDeferred):
                engine.index_file(row)
            encode.assert_not_called()
        class Vector:
            def astype(self, dtype):
                self.dtype = dtype
                return self
            def tobytes(self):
                return bytes(512)
        with patch("launcher_embeddings.media_samples", return_value=iter([(part,"0:00")])), \
             patch("launcher_embeddings.describe",return_value="A piano plays a chord."), \
             patch.object(engine,"encode",return_value=[Vector()]) as encode:
            engine.index_file(row)
            encode.assert_called_once_with(["title: none | text: A piano plays a chord."])
        self.cat.migrate_policy()
        with closing(self.cat.connect()) as db:
            results = db.execute("SELECT state,excerpt,length(vector) FROM files JOIN parts ON files.id=parts.file_id WHERE path=?",
                                 (row["path"],)).fetchall()
            self.assertEqual([tuple(x) for x in results],[("ready","0:00 · A piano plays a chord.",512)])

    def test_media_reuses_offline_live_worker_and_yields_to_user(self):
        from unittest.mock import patch
        from launcher_media import MediaDeferred, describe
        part = {"type":"input_audio","input_audio":{"data":"UklGRg==","format":"wav"}}
        with patch("launcher_media.subprocess.run") as call:
            with self.assertRaises(MediaDeferred):
                describe(part, allow_load=False)
            call.assert_not_called()
            call.return_value.stdout = json.dumps({"answer":"Bell ringing."})
            self.assertEqual(describe(part, True), "Bell ringing.")
            argv = call.call_args.args[0]
            self.assertTrue(argv[-2].endswith("omni_live.py"))
            self.assertEqual(argv[-1], "--index")
            self.assertEqual(json.loads(call.call_args.kwargs["input"])["part"], part)
            call.return_value.stdout = json.dumps({"error":"Live is using Omni."})
            with self.assertRaises(MediaDeferred):
                describe(part, True)

    @unittest.skipUnless(os.environ.get("WHISPERPUNK_TEST_EMBEDDINGS"),"requires Studio and its installed search models")
    def test_studio_media_and_text_content_search_with_e_means(self):
        from PIL import Image, ImageDraw, ImageFont
        from subprocess import run
        from launcher_media import media_tool
        from launcher_worker import ROOT

        for index in range(64):
            (self.root / f"filler-{index}.txt").write_text(
                f"Apricots and plums are planted in row {index} of the test orchard."
            )
        (self.root / "quartz.txt").write_text(
            "The expedition submarine dived below the waves to explore an ancient shipwreck."
        )

        def card(path, text, background):
            picture = Image.new("RGB", (576, 208), background)
            font = ImageFont.truetype("/System/Library/Fonts/Menlo.ttc", 42)
            ImageDraw.Draw(picture).text((24,60), text, font=font, fill="white")
            picture.save(path)

        card(self.root / "chert.png", "BUILD TAG: LIME-742", "#204d3a")
        frame = self.root.parent / "middle.png"
        card(frame, "ORCHID GREENHOUSE", "#4c2060")
        voice = self.root.parent / "track.wav"
        def speak(path,text):
            run(["/usr/bin/say","-v","Samantha","-o",path,"--file-format=WAVE","--data-format=LEI16@16000",text], check=True)
        speak(self.root / "flint.wav","The brass telescope sits beside the violet notebook.")
        speak(voice,"The red lighthouse flashes twice each evening.")
        media_tool("ffmpeg",["-v","error","-loop","1","-framerate","12","-i",str(frame),"-i",str(voice),
                            "-c:v","libx264","-pix_fmt","yuv420p","-c:a","aac","-shortest",str(self.root / "slate.mp4")])
        media_tool("ffmpeg",["-v","error","-f","lavfi","-i",
                            "aevalsrc=if(lt(mod(t\\,0.50)\\,0.2)\\,0.35*sin(2*PI*840*t)\\,0):s=16000",
                            "-t","4","-c:a","pcm_s16le",str(self.root / "gneiss.wav")])

        self.cat.scan()
        vec=Embeddings(self.cat, ROOT/"model")
        vec.load()
        with closing(self.cat.connect()) as db:
            for row in db.execute("SELECT * FROM files WHERE state='pending'").fetchall():
                vec.index_file(row)
            vec.flush(db,True)
            media = db.execute("""SELECT kind,state,preview FROM files
                WHERE kind IN ('image','audio','video') ORDER BY kind""").fetchall()
            self.assertEqual(len(media),4)
            self.assertTrue(all(row["state"]=="ready" and row["preview"] for row in media), [dict(row) for row in media])
        self.assertEqual(json.loads(next(self.cat.store.glob("ivf-*/files.leann.meta.json")).read_text())["trainer"],"e-means")
        # Each search starts from the persisted LEANN segment, and filenames contain no query terms.
        cases = [( "underwater vessel diving into a ship wreck","quartz.txt"),
                 ("screenshot showing the build tag LIME-742","chert.png"),
                 ("someone saying the brass telescope sits by the violet notebook","flint.wav"),
                 ("a clip of repeated electronic beeps","gneiss.wav"),
                 ("video showing an orchid greenhouse","slate.mp4"),
                 ("the red lighthouse flashes twice each evening","slate.mp4")]
        for query, expected in cases:
            vec.readers.clear()
            self.assertEqual(vec.search(query,1)[0]["name"],expected,query)

        new = self.root/"fresh.txt"
        new.write_text("A violinist tunes the four violin strings with a tuning fork before the concert.")
        self.cat.changed({(1,str(new))})
        with closing(self.cat.connect()) as db:
            pending = self.cat.next_pending(db)
            self.assertEqual(pending["path"],str(new))
            vec.index_file(pending)
            self.assertGreater(db.execute("SELECT max(id) FROM parts").fetchone()[0],
                               db.execute("SELECT max(last_id) FROM segments").fetchone()[0])
        self.assertEqual(vec.search("How do I tune the strings of my violin?",1)[0]["name"],new.name)

        archive = self.root/"Satellite Telemetry Backups.zip"
        archive.write_bytes(b"Metadata indexing also works for an unreadable ZIP.")
        self.cat.changed({(1,str(archive))})
        with closing(self.cat.connect()) as db:
            vec.index_file(self.cat.next_pending(db))
            row=db.execute("SELECT state,count(p.id) FROM files f JOIN parts p ON p.file_id=f.id WHERE path=?",
                           (str(archive),)).fetchone()
            self.assertEqual(tuple(row),("metadata",1))
        self.assertEqual(vec.search("compressed backup archive of satellite telemetry",1)[0]["name"],archive.name)


class MailWorkflowTests(unittest.TestCase):
    def test_hourly_and_manual_runs_share_cursor_and_durable_delivery(self):
        import sqlite3
        from email.utils import formatdate
        from workflows import MailWorkflow
        with tempfile.TemporaryDirectory() as root:
            base=Path(root)
            cat=Catalog(base/"catalog",[base])
            corpus=base/"mail.sqlite"
            calls=[]
            def decide(rows):
                calls.append(len(rows))
                return {0}
            with closing(sqlite3.connect(corpus)) as source:
                source.executescript("CREATE TABLE documents(source TEXT PRIMARY KEY); CREATE TABLE chunks(source TEXT,text TEXT,metadata TEXT)")
                def add(name,when):
                    with source:
                        source.execute("INSERT INTO documents VALUES(?)",("gmail:"+name,))
                        source.execute("INSERT INTO chunks VALUES(?,?,?)",("gmail:"+name,
                            "Subject: "+name+"\nDate: "+formatdate(when,usegmt=True)+"\n\nPlease review.",'{"offset":0}'))
                add("history",100)
                flow=MailWorkflow(cat,corpus,decide)
                flow.control("engine_studio")  # Use the synthetic classifier for this receipt test.
                flow.control("enable",now=200)
                add("backfill",150)
                add("Interview",201)
                self.assertGreater(flow.tick(202),1)
                self.assertEqual(calls,[])
                flow.control("run",now=202)
                flow.tick(202)
                with closing(cat.connect()) as db:
                    notice,_=cat.notices.next(db,202)
                    self.assertEqual((notice["kind"],notice["detail"]),("important_mail","Interview"))
                    cat.notices.acknowledge(db,notice["id"])
                resumed=MailWorkflow(cat,corpus,decide)
                resumed.tick(3802)
                self.assertEqual(calls,[1])
                add("New deadline",3900)
                resumed.control("run",now=4000)
                def down(_):
                    raise OSError("offline")
                resumed.decide=down
                resumed.tick(4000)
                self.assertEqual(resumed.control("status")["due"],4300)
                resumed.decide=decide
                resumed.tick(4300)
                self.assertEqual(calls,[1,1])
                resumed.control("disable")
                self.assertFalse(resumed.control("run")["enabled"])

    def test_telegram_delivery_obeys_retry_after_and_retains_uncertain_receipts(self):
        from workflows import MailWorkflow
        from workflow_telegram import RetryAfter
        with tempfile.TemporaryDirectory() as root:
            cat=Catalog(Path(root)/"catalog",[Path(root)])
            attempts=[]
            def deliver(title,body):
                attempts.append((title,body))
                if len(attempts)==1:
                    raise RetryAfter(30)
                return 17
            flow=MailWorkflow(cat,notify=deliver)
            with closing(cat.connect()) as db, db:
                db.execute("INSERT INTO mail_telegram VALUES(1,'Synthetic alert','queued',0,NULL)")
            self.assertEqual(flow.deliver(100),30)
            flow.deliver(120)
            flow.deliver(130)
            flow.deliver(500)
            self.assertEqual(attempts,[("Important mail","Synthetic alert")]*2)
            with closing(cat.connect()) as db:
                row=db.execute("SELECT state,receipt,body FROM mail_telegram").fetchone()
                self.assertEqual(tuple(row),("delivered",17,""))


if __name__=="__main__":
    unittest.main()
