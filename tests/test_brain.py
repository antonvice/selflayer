import concurrent.futures
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest
import urllib.error
import urllib.request
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import brain
from brain_store import Store


class MemoryTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(
            dir="/private/tmp" if sys.platform == "darwin" else None
        )
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.store = Store(self.root)
        self.addCleanup(lambda: self.store.db.close())
        self.fact = dict(
            subject="person:maya", predicate="owns", object="bike:rose29", polarity=True
        )
        self.first = dict(
            text="Maya owns a Rose 29.",
            key="one",
            fact=self.fact,
            effective_from="2026-12-01",
            source="inventory",
        )
        self.one = self.store.write("lab", "agentA", "remember", self.first)
        self.change = dict(
            text="Maya sold the Rose 29.",
            fact=dict(self.fact, polarity=False),
            key="two",
            target=self.one["id"],
            expected_revision=self.one["revision"],
            effective_from="2026-12-08",
        )

    def recall(self, query="Maya", **kwargs):
        return self.store.read("lab", "recall", dict(query=query, **kwargs))

    def test_time_scope_idempotency_and_restore(self):
        two = self.store.write("lab", "agentB", "correct", self.change)
        self.assertEqual(self.recall()["results"][0]["id"], two["id"])
        self.assertEqual(
            self.recall(as_of="2026-12-07")["results"][0]["id"], self.one["id"]
        )
        self.assertEqual(
            self.recall(known_at=self.one["recorded_at"])["results"][0]["id"],
            self.one["id"],
        )
        self.assertEqual(self.recall("unsupported price")["status"], "unknown")
        self.assertEqual(
            self.store.write("lab", "agentA", "remember", self.first)["id"],
            self.one["id"],
        )
        with self.assertRaisesRegex(ValueError, "reused"):
            self.store.write(
                "lab", "agentA", "remember", dict(self.first, text="different")
            )
        graph = self.store.read("lab", "neighborhood", dict(id=two["id"], history=True))
        self.assertEqual({n["id"] for n in graph["nodes"]}, {self.one["id"], two["id"]})
        self.assertEqual(graph["edges"][0]["type"], "supersedes")
        from shutil import copytree

        dest = self.root / "restore"
        copytree(self.root / "vault", dest / "vault")
        restored = Store(dest)
        try:
            self.assertEqual(
                restored.read("lab", "recall", dict(query="Rose")), self.recall("Rose")
            )
            self.assertEqual(
                restored.read("lab", "neighborhood", dict(id=two["id"], history=True)),
                graph,
            )
        finally:
            restored.db.close()

    def test_conflict_stale_and_private(self):
        two = self.store.write(
            "lab", "agentB", "remember", dict(self.change, key="independent")
        )
        self.assertEqual(self.recall()["status"], "conflict")
        self.assertIn(
            two["id"], [v["conflicts_with"] for v in self.recall()["results"]]
        )
        decoy = self.store.write(
            "private",
            "agentC",
            "remember",
            dict(key="private", text="Maya private decoy"),
        )
        with self.assertRaisesRegex(ValueError, "scope"):
            self.store.write(
                "lab",
                "agentA",
                "link",
                {
                    "from": self.one["id"],
                    "target": decoy["id"],
                    "expected_revision": decoy["revision"],
                    "type": "uses",
                    "text": "try",
                    "key": "bad",
                },
            )
        self.assertEqual(self.recall("decoy")["status"], "unknown")
        note = self.root / "vault" / self.one["path"]
        note.rename(note.with_name("Maya.md"))
        note = note.with_name("Maya.md")
        note.write_text(
            note.read_text().replace("Maya owns a Rose 29.", "Revised navigation text.")
        )
        hit = self.recall("navigation")["results"][0]
        self.assertTrue(hit["stale"])
        self.assertEqual(hit["path"], "notes/Maya.md")
        self.assertEqual(hit["text"], self.one["text"])
        duplicate = note.with_name("duplicate.md")
        duplicate.write_bytes(note.read_bytes())
        with self.assertRaisesRegex(ValueError, "Duplicate"):
            self.recall()
        duplicate.unlink()

    def test_late_source_import_and_two_hops_respect_scope(self):
        original = self.root / "vault" / self.one["path"]
        snapshot = original.read_bytes()
        two = self.store.write("lab", "agentB", "correct", self.change)
        original.unlink()
        self.recall()
        original.write_bytes(snapshot)
        self.assertEqual([r["id"] for r in self.recall()["results"]], [two["id"]])
        b = self.store.write(
            "lab", "agentA", "remember", dict(text="Inventory", key="b")
        )
        c = self.store.write("lab", "agentA", "remember", dict(text="Project", key="c"))
        private = self.store.write(
            "private", "agentA", "remember", dict(text="Inventory decoy", key="decoy")
        )
        for source, target in [(two, b), (b, c)]:
            self.store.write(
                "lab",
                "agentA",
                "link",
                {
                    "from": source["id"],
                    "target": target["id"],
                    "expected_revision": target["revision"],
                    "type": "part_of",
                    "text": "Inventory evidence",
                    "key": source["id"],
                },
            )
        graph = self.store.read("lab", "neighborhood", {"id": two["id"], "depth": 2})
        self.assertEqual(
            {n["id"] for n in graph["nodes"]}, {two["id"], b["id"], c["id"]}
        )
        with self.assertRaisesRegex(ValueError, "scope"):
            self.store.read("lab", "neighborhood", {"id": private["id"], "depth": 2})

    def test_crash_replay_and_forget(self):
        with patch.object(self.store, "apply", side_effect=OSError("injected crash")):
            with self.assertRaises(OSError):
                self.store.write("lab", "agentB", "correct", self.change)
        self.store.db.close()
        self.store = Store(self.root)
        two = self.store.write("lab", "agentB", "correct", self.change)
        self.assertEqual(self.recall()["results"][0]["id"], two["id"])
        with self.assertRaisesRegex(ValueError, "superseded"):
            self.store.write(
                "lab", "agentC", "correct", dict(self.change, key="racing")
            )
        self.store.write(
            "lab",
            "agentB",
            "forget",
            dict(key="gone", target=two["id"], expected_revision=two["revision"]),
        )
        self.assertEqual(self.recall()["status"], "unknown")

    def test_capture_starts_service_on_demand(self):
        scratch = self.root / "fresh"
        spawned = []
        popen = subprocess.Popen

        def start(*args, **kwargs):
            child = popen(*args, **kwargs)
            spawned.append(child)
            return child

        with (
            patch.object(brain, "ROOT", scratch),
            patch.dict(
                os.environ,
                {
                    "SELFLAYER_BRAIN_HOME": str(scratch),
                    "SELFLAYER_BRAIN_LEXICAL_ONLY": "1",
                },
            ),
            patch.object(brain.subprocess, "Popen", start),
        ):
            try:
                note = {"value": "Remember case 29", "key": "once"}
                first = brain.launcher("brain_remember", note)
                retry = brain.launcher("brain_remember", note)
                found = brain.launcher("brain_recall", {"query": "case 29"})
                self.assertEqual(first["id"], retry["id"])
                self.assertEqual([r["id"] for r in found["results"]], [first["id"]])
                self.assertEqual(len(spawned), 1)
            finally:
                for child in spawned:
                    child.terminate()
                    child.wait(5)

    def test_transport_clients_graph_access_and_concurrent_updates(self):
        env = dict(
            os.environ,
            SELFLAYER_BRAIN_HOME=str(self.root),
            SELFLAYER_BRAIN_LEXICAL_ONLY="1",
        )
        with patch.object(brain, "ROOT", self.root):
            brain.grant("alpha", "lab", True)
            brain.grant("beta", "lab", True)
            brain.grant("reader", "private")
            proc = subprocess.Popen(
                [sys.executable, "-B", brain.__file__, "serve"], env=env
            )
            try:
                for _ in range(100):
                    if (self.root / "brain.sock").exists():
                        break
                    time.sleep(0.03)

                def change(c):
                    try:
                        return brain.request(c, "correct", self.change)["id"]
                    except ValueError:
                        return None

                with concurrent.futures.ThreadPoolExecutor(2) as pool:
                    replacements = [v for v in pool.map(change, ["alpha", "beta"]) if v]
                self.assertEqual(len(replacements), 1)
                self.assertEqual(
                    brain.request("reader", "recall", {"query": "rose"})["status"],
                    "unknown",
                )
                with self.assertRaisesRegex(ValueError, "grant"):
                    brain.request("reader", "remember", self.first)
                url = brain.request("alpha", "viewer", {})["url"]
                from urllib.parse import urlsplit, parse_qs

                parsed = urlsplit(url)
                token = parse_qs(parsed.fragment)["session"][0]
                endpoint = url.split("#")[0] + "api/neighborhood"
                body = json.dumps({"id": replacements[0], "history": True}).encode()
                for headers, status in [
                    ({}, 403),
                    (
                        {
                            "Authorization": "Bearer " + token,
                            "Origin": "http://evil.invalid",
                        },
                        403,
                    ),
                    (
                        {"Authorization": "Bearer " + token, "Host": "wrong.invalid"},
                        403,
                    ),
                ]:
                    with self.assertRaises(urllib.error.HTTPError) as failure:
                        urllib.request.urlopen(
                            urllib.request.Request(
                                endpoint, data=body, headers=headers
                            ),
                            timeout=3,
                        )
                    self.assertEqual(failure.exception.code, status)
                    failure.exception.close()
                with urllib.request.urlopen(
                    urllib.request.Request(
                        endpoint,
                        data=body,
                        headers={"Authorization": "Bearer " + token},
                    )
                ) as response:
                    self.assertEqual(len(json.load(response)["nodes"]), 2)
            finally:
                proc.terminate()
                proc.wait(5)
