import array
from contextlib import closing
import os
from pathlib import Path
import re
import sqlite3
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

SCRIPTS = Path(
    os.environ.get(
        "BRAIN_TEST_SCRIPTS", Path(__file__).resolve().parents[1] / "scripts"
    )
)
sys.path.insert(0, str(SCRIPTS))
from brain_store import Store
from brain_semantic import DIM, SemanticIndex, encode


def toy_encoder(texts, role):
    def vector(text):
        s = text.casefold()
        position = 0 if any(t in s for t in ("door", "flowerpot")) else 1
        values = [0.0] * DIM
        values[position] = 1.0
        return array.array("f", values).tobytes()

    return [vector(t) for t in texts]


class SemanticTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.store = Store(self.root)
        self.addCleanup(self.store.db.close)
        self.index = SemanticIndex(self.root, self.store.db, toy_encoder)
        self.store.semantic = self.index
        self.addCleanup(self.index.pool.shutdown)

    def note(self, text, scope="lab"):
        return self.store.write(
            scope, "tester", "remember", {"text": text, "key": text}
        )

    def recall(self, q):
        for _ in range(400):
            found = self.store.read("lab", "recall", {"query": q})
            if not found["semantic_pending"]:
                return found
            time.sleep(0.05)
        self.fail("Timed out waiting for semantic search")

    def test_scope_edits_tombstones_and_fallback(self):
        one = self.note("Inside the flowerpot.")
        self.note("flowerpot secret from another scope", "private")
        self.assertEqual([r["id"] for r in self.recall("door")["results"]], [one["id"]])
        note = self.root / "vault" / one["path"]
        note.write_text(
            note.read_text().replace("Inside the flowerpot.", "An aquarium.")
        )
        self.assertEqual(self.recall("door")["status"], "unknown")
        self.assertEqual(
            self.recall("aquarium")["results"][0]["matched_by"], ["words", "meaning"]
        )
        self.store.write(
            "lab",
            "tester",
            "forget",
            dict(target=one["id"], key="gone", expected_revision=one["revision"]),
        )
        self.assertEqual(self.recall("aquarium")["results"], [])
        self.note("Exact archive reference")
        with patch.object(self.index, "encoder", side_effect=OSError("Studio offline")):
            data = self.recall("Exact archive")
            self.assertEqual(data["semantic"], "unavailable")
            self.assertEqual(data["results"][0]["matched_by"], ["words"])

    def test_cold_encoder_does_not_block_save_or_word_results(self):
        gate = threading.Event()

        def slow_encoder(texts, role):
            if not gate.wait(3):
                raise AssertionError("Capture or lexical lookup waited on model IO")
            return toy_encoder(texts, role)

        self.index.encoder = slow_encoder
        try:
            one = self.note("Spare flowerpot")
            hit = self.store.read("lab", "recall", {"query": "flowerpot"})
            self.assertEqual(one["index_status"]["semantic"], "pending")
            self.assertTrue(hit["semantic_pending"])
            self.assertEqual(hit["results"][0]["id"], one["id"])
        finally:
            gate.set()
        self.assertEqual(self.recall("door")["results"][0]["id"], one["id"])
        self.assertEqual(
            self.note("Spare flowerpot")["index_status"]["semantic"], "ready"
        )

    def test_semantic_citations_follow_historical_corrections(self):
        old = self.store.write(
            "lab",
            "tester",
            "remember",
            dict(key="old", text="Inside a flowerpot.", effective_from="2026-12-01"),
        )
        self.assertEqual(self.recall("door")["results"][0]["id"], old["id"])
        new = self.store.write(
            "lab",
            "tester",
            "correct",
            dict(
                target=old["id"],
                expected_revision=old["revision"],
                key="new",
                text="Moved near a flowerpot.",
                effective_from="2026-12-08",
            ),
        )
        self.assertEqual([r["id"] for r in self.recall("door")["results"]], [new["id"]])
        hist = self.store.read("lab", "recall", dict(query="door", as_of="2026-12-06"))
        self.assertEqual([r["id"] for r in hist["results"]], [old["id"]])

    @unittest.skipUnless(
        os.environ.get("SELFLAYER_TEST_STUDIO_MEMORY"), "live local Studio"
    )
    def test_real_paraphrases(self):
        self.index.encoder = encode
        notes = [
            "The spare house key is hidden beneath the terracotta flowerpot.",
            "The bicycle tires need air before the weekend ride.",
            "Our accountant sends the quarterly invoice by email.",
            "Meeting notes go in the blue folder.",
        ]
        ids = [self.note(n)["id"] for n in notes]
        for query, idx in [
            ("Where did I stash my backup door opener?", 0),
            ("Which container holds our conference minutes?", 3),
            ("Куда я спрятал запасной ключ от дома?", 0),
        ]:
            self.assertFalse(
                set(re.findall(r"\w+", query.lower()))
                & set(re.findall(r"\w+", notes[idx].lower()))
            )
            data = self.recall(query)
            self.assertEqual(data["semantic"], "ready")
            first = data["results"][0]
            self.assertEqual(first["id"], ids[idx])
            self.assertEqual(first["matched_by"], ["meaning"])
            print(
                "Synthetic paraphrase:",
                query,
                "=>",
                first["excerpt"],
                first["similarity"],
            )
        self.assertEqual(
            self.recall("What's the surface temperature on Venus?")["status"], "unknown"
        )

    @unittest.skipUnless(
        os.environ.get("SELFLAYER_TEST_EMEANS"), "requires installed search runtime"
    )
    def test_stored_leann_and_memory_centroids(self):
        import numpy as np
        import faiss
        from launcher_embeddings import Embeddings
        from search_clusters import e_means
        from types import SimpleNamespace
        import threading

        vectors = np.random.default_rng(451).normal(size=(96, DIM)).astype(np.float32)
        vectors /= np.linalg.norm(vectors, axis=1, keepdims=True)
        captured = []

        def train(v, k):
            centers = e_means(v, k)
            captured.append(centers.copy())
            return centers

        with closing(sqlite3.connect(self.index.path)) as db, db:
            db.executemany(
                "INSERT INTO memory_vectors(chunk,scope,vector) VALUES(?,'lab',?)",
                ((str(i), v.tobytes()) for i, v in enumerate(vectors)),
            )
            with patch("brain_semantic.e_means", side_effect=train):
                self.index.partition(db, "lab")
            stored = db.execute(
                "SELECT vector FROM memory_centers ORDER BY bucket"
            ).fetchall()
            np.testing.assert_allclose(
                np.frombuffer(b"".join(r[0] for r in stored), dtype=np.float32).reshape(
                    -1, DIM
                ),
                captured[-1],
            )
            self.assertEqual(
                db.execute(
                    "SELECT count(DISTINCT bucket) FROM memory_vectors"
                ).fetchone()[0],
                3,
            )
            db.execute("CREATE TABLE parts(id INTEGER PRIMARY KEY,vector BLOB)")
            db.execute(
                "CREATE TABLE segments(block INTEGER PRIMARY KEY,last_id INTEGER)"
            )
            db.executemany(
                "INSERT INTO parts VALUES(?,?)",
                (
                    (i + 1, v.astype(np.float16).tobytes())
                    for i, v in enumerate(vectors)
                ),
            )
            runtime = SimpleNamespace(
                catalog=SimpleNamespace(store=self.root),
                readers={},
                reader_lock=threading.Lock(),
            )
            with patch("search_clusters.e_means", side_effect=train):
                Embeddings.publish(runtime, db, 0, 96)
            ix = faiss.read_index(str(next(self.root.glob("ivf-*/*.index"))))
            actual = ix.quantizer.reconstruct_n(0, ix.nlist)
            self.assertEqual(ix.ntotal, 96)
            np.testing.assert_allclose(actual, captured[-1], atol=1e-6)
