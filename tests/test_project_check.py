import os
from pathlib import Path
import sys
import tempfile
import threading
import time
import unittest

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"scripts"))
from project_check import run

class ProjectChecks(unittest.TestCase):
    def test_parent_disconnect_stops_descendants_and_preserves_bounded_output(self):
        with tempfile.TemporaryDirectory() as temp:
            start = Path(temp)/"ready"
            code = ("import os,subprocess,sys,time; from pathlib import Path; "
                    "p=subprocess.Popen([sys.executable,'-c','import time; time.sleep(90)']); "
                    "print('x'*10000,flush=True); Path('ready').write_text(str(p.pid)); time.sleep(90)")
            reader,writer = os.pipe()
            with os.fdopen(reader,"rb") as pipe:
                result=[]
                worker=threading.Thread(target=lambda:result.append(run(temp,[[sys.executable,"-c",code]],pipe,5)))
                worker.start()
                try:
                    until=time.monotonic()+3
                    while not start.exists() and time.monotonic()<until:time.sleep(.01)
                    self.assertTrue(start.exists())
                finally:
                    os.close(writer)
                    worker.join(5)
                self.assertFalse(worker.is_alive())
                self.assertEqual(result[0]["state"],"cancelled")
                self.assertLessEqual(len(result[0]["detail"].encode()),4096)
                pid=int(start.read_text())
                limit=time.monotonic()+1
                while time.monotonic()<limit:
                    try:os.kill(pid,0)
                    except ProcessLookupError:break
                    time.sleep(.01)
                else:self.fail("A cancelled check left a descendant running")

    def test_deadline_and_stderr_tail(self):
        reader,writer=os.pipe()
        try:
            with os.fdopen(reader,"rb") as pipe:
                result=run(".",[[sys.executable,"-c","import time;time.sleep(20)"]],pipe,.2)
                self.assertEqual(result["state"],"timed_out")
                result=run(".",[[sys.executable,"-c","import sys;sys.stderr.write('bad fixture');sys.exit(3)"]],pipe)
                self.assertEqual(result,{"state":"failed","detail":"bad fixture"})
        finally:
            os.close(writer)
