import io
import json
import os
from pathlib import Path
import socket
import sys
import tempfile
import threading
import unittest
from unittest.mock import Mock

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
sys.path.insert(0, str(SCRIPTS))
from launcher_tabs import Browser, FIRST_TAB_ID, OpenTabs, clean_url, frame, frames, socket_path


def put(tab=10, title="EME clustering", text="Centroids update online", url="https://example.test/algorithm?q=private#tracking"):
    return dict(op="put", tab=tab, url=url, name=title, text=text)


class TabTests(unittest.TestCase):
    @unittest.skipUnless(os.getenv("WHISPERPUNK_TEST_EMBEDDINGS"), "requires the local search model")
    def test_open_tab_semantic_retrieval_uses_shared_embedder_and_expires(self):
        from launcher_embeddings import Embeddings
        root = Path.home() / "Library/Application Support/Whisperpunk/Search/model"
        engine = Embeddings(None, root)
        engine.load()
        tabs = OpenTabs()
        browser = Browser(None)
        rows=[put(1,"EME","Groups incoming observations into clusters, updating their centroids incrementally."),
              put(2,"Walnut loaf","Bake banana bread with flour, nuts and cinnamon.","https://baker.test/recipes")]
        for item in rows:
            tabs.update(browser,item)
        matrix=engine.encode([r["name"]+"\n"+r["text"] for r in rows])
        for i, row in enumerate(tabs.rows.values()):
            row.update(vector=matrix[i],pending=False)
        q="online grouping of streaming data points"
        self.assertFalse(tabs.search(q))
        results=tabs.search(q,10,engine.query_vector(q)[0])
        self.assertEqual(results[0]["name"],"EME")
        tabs.update(browser,dict(op="drop",tab=1))
        self.assertFalse(any(r["name"]=="EME" for r in tabs.search(q,10,engine.query_vector(q)[0])))

    def test_native_frames_and_metadata_bounds(self):
        self.assertEqual(list(frames(io.BytesIO(frame({"sample":"привет"})))), [{"sample":"привет"}])
        for bad in [b"\x01", b"\xff"*4, frame({"a":1})[:-1]]:
            with self.assertRaises(ValueError):
                list(frames(io.BytesIO(bad)))
        for url in ["file:///etc/passwd","https://user:secret@host.test/page","chrome://settings","http://[z"]:
            self.assertIsNone(clean_url(url))

    def test_profiles_revisions_missing_tabs_and_selected_excerpts(self):
        tabs = OpenTabs()
        a,b = Browser(None),Browser(None)
        tabs.update(a,put())
        tabs.update(b,put(title="Other profile",text="Different document"))
        rows=tabs.search("centroids")
        self.assertEqual(len(rows),1)
        self.assertEqual([row["name"] for row in tabs.list_open(1)],["EME clustering"])
        self.assertEqual([row["name"] for row in tabs.list_open(10)],["EME clustering","Other profile"])
        ident=rows[0]["id"]
        self.assertTrue(FIRST_TAB_ID <= ident < 2**53)
        self.assertNotIn("private", json.dumps(rows))
        self.assertNotIn("private", tabs.attachment(ident)["text"])
        tabs.update(a,put())
        self.assertEqual(tabs.search("centroids")[0]["id"],ident)
        engine=Mock()
        docs=tabs.question("in one of them I have the cool algorithm EME, tell me about it", engine)
        self.assertEqual([d["name"] for d in docs],["EME clustering"])
        engine.query_vector.assert_not_called()
        tabs.update(a,put(title="New location", text="delta",url="https://next.test/"))
        with self.assertRaisesRegex(ValueError,"closed"):
            tabs.attachment(ident)
        self.assertFalse(tabs.search("centroids"))
        tabs.update(a,dict(op="drop",tab=10))
        self.assertFalse(tabs.search("delta"))
        self.assertEqual(len(tabs.search("Different")),1)
        tabs.disconnect(b)
        self.assertEqual(tabs.list_open(10),[])
        self.assertFalse(tabs.search("Different"))
        with self.assertRaisesRegex(ValueError,"No matching"):
            tabs.question("unknown", engine)

    def test_focus_rejects_a_tab_replaced_during_activation(self):
        tabs = OpenTabs()
        browser = Browser(None)
        tabs.update(browser, put())
        ident = tabs.search("EME")[0]["id"]

        def race(msg):
            tabs.update(browser, put(title="Different page"))
            tabs.update(browser, dict(op="focused", request=msg["request"], tab=10, ok=True))

        browser.send = race
        with self.assertRaisesRegex(ValueError, "changed"):
            tabs.focus(ident)

    def test_private_bridge_focus_ack_and_abrupt_disconnect(self):
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder)
            tabs=OpenTabs()
            tabs.serve(root)
            socket_file=socket_path(root)
            try:
                with socket.socket(socket.AF_UNIX) as peer:
                    peer.connect(str(socket_file))
                    peer.sendall(frame(put()))
                    with tabs.changed:
                        self.assertTrue(tabs.changed.wait_for(lambda:bool(tabs.rows),2))
                    ident=tabs.search("EME")[0]["id"]
                    with peer.makefile("rb") as source:
                        def respond():
                            msg=next(frames(source))
                            self.assertEqual(msg["url"],"https://example.test/algorithm")
                            peer.sendall(frame(dict(op="focused",request=msg["request"],tab=msg["tab"],ok=True)))
                        task=threading.Thread(target=respond)
                        task.start()
                        tabs.focus(ident)
                        task.join(2)
                with tabs.changed:
                    self.assertTrue(tabs.changed.wait_for(lambda:not tabs.rows,2))
                self.assertEqual(list(root.iterdir()),[])
            finally:
                tabs.listener.close()
                socket_file.unlink(missing_ok=True)
                socket_file.parent.rmdir()
