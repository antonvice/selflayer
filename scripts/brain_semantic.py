"""Rebuildable, scope-local embeddings served exclusively by local Unsloth Studio."""

import array
from collections import OrderedDict
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
import math
import os
from pathlib import Path
import sqlite3
import time

from search_clusters import e_means

MODEL = "unsloth/embeddinggemma-2"
REPO = MODEL + "-GGUF"
BLOB = "0d4350867eddbb94af485501a3d07e9374c47779d88f8a39cd1abd6a8e2d0901"
SNAPSHOT = "031f0d4b35536f69ab3509d4893c923264fcf253"
IDENTITY = f"llama-server:{MODEL}:{REPO}:mean"
DIM = 256
SPACE = f"{IDENTITY}/{SNAPSHOT}/{BLOB}/doc-none-query-search/l2-256/heading-v1"
MIN_SCORE = 0.72


def encode(texts, role):
    import studio_api as studio

    cache = Path(
        os.environ.get(
            "HF_HUB_CACHE",
            Path(os.environ.get("HF_HOME", Path.home() / ".cache/huggingface")) / "hub",
        )
    )
    weights = (
        cache
        / "models--unsloth--embeddinggemma-2-GGUF"
        / "snapshots"
        / SNAPSHOT
        / "embeddinggemma-2-F16.gguf"
    )
    status = studio.request("/api/settings/embedding-model", owner=True, timeout=4)
    if (
        status.get("embedding_model") != MODEL
        or status.get("embedding_gguf_repo") != REPO
        or not weights.is_file()
        or weights.resolve().name != BLOB
    ):
        raise ValueError("Memory embedding configuration changed")
    prompt = {
        "query": "task: search result | query: ",
        "document": "title: none | text: ",
    }[role]
    data = studio.request(
        "/v1/embeddings",
        {
            "model": MODEL,
            "encoding_format": "float",
            "input": [prompt + t for t in texts],
        },
        timeout=30,
    )
    rows = sorted(data["data"], key=lambda r: r["index"])
    if data.get("model") != IDENTITY or [r["index"] for r in rows] != list(
        range(len(texts))
    ):
        raise ValueError("Unexpected embedding response")
    result = []
    for row in rows:
        vec = row["embedding"]
        if len(vec) != 768:
            raise ValueError("Unexpected embedding dimension")
        vec = vec[:DIM]
        norm = math.sqrt(sum(x * x for x in vec))
        if not math.isfinite(norm) or norm <= 0:
            raise ValueError("Invalid embedding")
        result.append(array.array("f", (x / norm for x in vec)).tobytes())
    return result


def cosine(left, right):
    return sum(
        x * y for x, y in zip(memoryview(left).cast("f"), memoryview(right).cast("f"))
    )


class SemanticIndex:
    def __init__(self, root, db, encoder=encode):
        self.path = root / "state/brain.sqlite3"
        self.encoder = encoder
        self.pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="brain-embed")
        self.jobs = {}
        self.queries = OrderedDict()
        self.retry_at = 0
        db.create_function("brain_cosine", 2, cosine, deterministic=True)
        db.executescript("""
          CREATE TABLE IF NOT EXISTS memory_space(fingerprint TEXT PRIMARY KEY);
          CREATE TABLE IF NOT EXISTS memory_vectors(chunk TEXT PRIMARY KEY,scope TEXT NOT NULL,
            vector BLOB NOT NULL, bucket INTEGER NOT NULL DEFAULT -1);
          CREATE INDEX IF NOT EXISTS memory_buckets ON memory_vectors(scope,bucket);
          CREATE TABLE IF NOT EXISTS memory_centers(scope TEXT,bucket INTEGER,vector BLOB,
            PRIMARY KEY(scope,bucket));
        """)
        with db:
            if not db.execute(
                "SELECT 1 FROM memory_space WHERE fingerprint=?", (SPACE,)
            ).fetchone():
                for table in ("memory_vectors", "memory_centers", "memory_space"):
                    db.execute("DELETE FROM " + table)
                db.execute("INSERT INTO memory_space VALUES(?)", (SPACE,))

    def work(self, scope, documents, query):
        with closing(sqlite3.connect(self.path, timeout=8)) as db:
            if documents:
                vectors = self.encoder([r[1] for r in documents], "document")
                with db:
                    # A direct edit may have invalidated a passage during inference.
                    db.executemany(
                        """INSERT OR IGNORE INTO memory_vectors(chunk,scope,vector)
                      SELECT ?,?,? WHERE EXISTS(SELECT 1 FROM chunks WHERE chunk=?)""",
                        (
                            (k, scope, v, k)
                            for (k, _), v in zip(documents, vectors, strict=True)
                        ),
                    )
                self.partition(db, scope)
            return self.encoder([query], "query")[0] if query else None

    @staticmethod
    def partition(db, scope):
        total, tail = db.execute(
            "SELECT count(*),sum(bucket=-1) FROM memory_vectors WHERE scope=?", (scope,)
        ).fetchone()
        if total < 64 or tail < max(32, total // 4):
            return
        import numpy as np

        rows = db.execute(
            "SELECT chunk,vector FROM memory_vectors WHERE scope=? ORDER BY chunk",
            (scope,),
        ).fetchall()
        vectors = np.frombuffer(b"".join(r[1] for r in rows), dtype=np.float32).reshape(
            -1, DIM
        )
        centers = e_means(vectors, min(96, total // 32))
        labels = np.argmax(vectors @ centers.T, axis=1)
        with db:
            db.execute("DELETE FROM memory_centers WHERE scope=?", (scope,))
            db.executemany(
                "INSERT INTO memory_centers VALUES(?,?,?)",
                ((scope, i, c.tobytes()) for i, c in enumerate(centers)),
            )
            db.executemany(
                "UPDATE memory_vectors SET bucket=? WHERE chunk=?",
                ((int(label), r[0]) for r, label in zip(rows, labels)),
            )

    def lookup(self, db, scope, query):
        # Called under the store lock. Inference never holds that lock.
        for key, job in list(self.jobs.items()):
            if job.done():
                del self.jobs[key]
                try:
                    vector = job.result()
                    if vector is not None:
                        self.queries[key] = vector
                        while len(self.queries) > 64:
                            self.queries.popitem(last=False)
                except Exception:
                    self.retry_at = time.monotonic() + 10
        if self.retry_at > time.monotonic():
            return None, "unavailable"
        key = (scope, query)
        vector = self.queries.get(key)
        if key in self.jobs:
            return vector, "pending"
        pending = db.execute(
            """SELECT c.chunk,c.body FROM chunks c JOIN events e ON e.id=c.event
            LEFT JOIN memory_vectors v ON v.chunk=c.chunk WHERE e.scope=? AND e.op!='forget'
            AND v.chunk IS NULL LIMIT 16""",
            (scope,),
        ).fetchall()
        if not pending and (not query or vector is not None):
            return vector, "ready"
        if (
            not pending
            and not db.execute(
                "SELECT 1 FROM memory_vectors WHERE scope=? LIMIT 1", (scope,)
            ).fetchone()
        ):
            return None, "empty"
        if len(self.jobs) < 3 and not any(k[0] == scope for k in self.jobs):
            self.jobs[key] = self.pool.submit(
                self.work,
                scope,
                [tuple(r) for r in pending],
                query if vector is None else None,
            )
        return vector, "pending"

    def candidates(self, db, scope, vector, valid, params, limit):
        centers = db.execute(
            "SELECT bucket,vector FROM memory_centers WHERE scope=?", (scope,)
        ).fetchall()
        # New chunks are always in the exact tail. Probe all small collections.
        probes = max(4, math.ceil(math.sqrt(len(centers))))
        if (
            len(centers) > probes
            and db.execute(
                "SELECT 1 FROM memory_vectors WHERE scope=? LIMIT 1 OFFSET 63", (scope,)
            ).fetchone()
        ):
            centers = sorted(centers, key=lambda r: cosine(r[1], vector), reverse=True)[
                :probes
            ]
        buckets = [-1] + [r[0] for r in centers]
        sql = f"""SELECT e.*,c.chunk,c.anchor,c.body AS excerpt,brain_cosine(v.vector,?) AS similarity
            FROM chunks c JOIN events e ON e.id=c.event JOIN memory_vectors v ON v.chunk=c.chunk
            WHERE {valid} AND v.scope=? AND v.bucket IN ({",".join("?" for _ in buckets)})
            AND similarity>=? ORDER BY similarity DESC LIMIT ?"""
        return db.execute(
            sql, (vector, *params, scope, *buckets, MIN_SCORE, limit)
        ).fetchall()
