"""Markdown originals, immutable events and disposable SQLite projections."""

import hashlib
import json
import os
import re
import sqlite3
import tempfile
import uuid
from collections import deque
from datetime import date, datetime, timezone
from pathlib import Path

EDGES = {"part_of", "uses", "depends_on", "supports", "contradicts", "supersedes"}
WRITES = {"remember", "correct", "link", "forget"}


def digest(value):
    return "sha256:" + hashlib.sha256(value.encode()).hexdigest()


def field(value, limit=32000):
    if not isinstance(value, str) or not value.strip() or len(value) > limit:
        raise ValueError("Missing or oversized text field")
    return value.strip()


def encode(obj):
    return json.dumps(obj, sort_keys=True, ensure_ascii=False, separators=(",", ":"))


def markdown(meta, body):
    # A JSON object is a YAML flow mapping. The vault needs no custom YAML tags.
    return "---\n" + encode(meta) + "\n---\n" + body + "\n"


def parse(path):
    if path.is_symlink():
        raise ValueError("Vault symlinks are unsupported")
    raw = path.read_text()
    header, sep, body = raw.removeprefix("---\n").partition("\n---\n")
    if not raw.startswith("---\n") or not sep:
        raise ValueError("Invalid Markdown frontmatter")
    return json.loads(header), body.removesuffix("\n"), digest(raw)


def durable(path, text):
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as f:
        tmp = f.name
        try:
            f.write(text.encode())
            f.flush()
            os.fsync(f.fileno())
            os.replace(tmp, path)
            fd = os.open(path.parent, os.O_RDONLY)
            try:
                os.fsync(fd)
            finally:
                os.close(fd)
        finally:
            Path(tmp).unlink(missing_ok=True)


def timestamp():
    return datetime.now(timezone.utc).isoformat(timespec="microseconds")


def known_time(value):
    value = datetime.fromisoformat(field(value).replace("Z", "+00:00"))
    if value.tzinfo is None:
        raise ValueError("known_at requires a timezone")
    return value.astimezone(timezone.utc).isoformat(timespec="microseconds")


class Store:
    """Called serially by the daemon. Journal replay also repairs interrupted writes."""

    def __init__(self, root):
        self.semantic = None
        self.notes = root / "vault/notes"
        self.journal = root / "vault/journal"
        for directory in (self.notes, self.journal, root / "state"):
            directory.mkdir(mode=0o700, parents=True, exist_ok=True)
        self.db = sqlite3.connect(root / "state/brain.sqlite3", check_same_thread=False)
        self.db.row_factory = sqlite3.Row
        self.db.executescript("""
          PRAGMA journal_mode=WAL;
          PRAGMA synchronous=FULL;
          CREATE TABLE IF NOT EXISTS events(id TEXT PRIMARY KEY,scope TEXT,client TEXT,key TEXT,
            request_hash TEXT,op TEXT,target TEXT,effective TEXT,recorded TEXT,rev TEXT,
            data TEXT,body TEXT,UNIQUE(scope,client,key));
          CREATE UNIQUE INDEX IF NOT EXISTS event_note ON events(json_extract(data,'$.note_id'));
          CREATE INDEX IF NOT EXISTS history ON events(scope,target,effective,recorded);
          CREATE TABLE IF NOT EXISTS edges(scope TEXT,src TEXT,dst TEXT,kind TEXT,event TEXT PRIMARY KEY);
          CREATE INDEX IF NOT EXISTS outgoing ON edges(scope,src);
          CREATE INDEX IF NOT EXISTS incoming ON edges(scope,dst);
          CREATE TABLE IF NOT EXISTS notes(id TEXT PRIMARY KEY,path TEXT,rev TEXT);
          CREATE TABLE IF NOT EXISTS stamps(path TEXT PRIMARY KEY,mtime INTEGER,size INTEGER,inode INTEGER);
          CREATE VIRTUAL TABLE IF NOT EXISTS chunks USING fts5(event UNINDEXED,chunk UNINDEXED,
            anchor UNINDEXED,body,terms,tokenize='unicode61');
        """)
        self.stamps = {
            self.notes / r[0]: tuple(r)[1:]
            for r in self.db.execute("SELECT * FROM stamps")
        }
        self.note_locations = None
        applied = {r[0] for r in self.db.execute("SELECT id FROM events")}
        for path in sorted(self.journal.glob("*.md")):
            if path.stem not in applied:
                meta, body, rev = parse(path)
                if meta["id"] != path.stem:
                    raise ValueError("Journal ID mismatch")
                if self.note_locations is None:
                    self.note_locations = {
                        parse(p)[0]["note_id"]: p for p in self.notes.glob("*.md")
                    }
                self.apply(meta, body, rev)
        self.refresh()

    def apply(self, meta, body, rev):
        ident = meta["id"]
        note = self.notes / (meta["note_id"] + ".md")
        if not note.exists() and not (
            self.note_locations and meta["note_id"] in self.note_locations
        ):
            durable(note, markdown({"note_id": meta["note_id"], "schema": 1}, body))
        with self.db:
            self.db.execute(
                "INSERT INTO events VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
                (
                    ident,
                    meta["scope"],
                    meta["client"],
                    meta["key"],
                    meta["request_hash"],
                    meta["op"],
                    meta.get("target"),
                    meta["effective"],
                    meta["recorded"],
                    rev,
                    encode(meta),
                    body,
                ),
            )
            if meta["op"] in ("correct", "link"):
                dest = meta["target"]
                src = ident if meta["op"] == "correct" else meta["from"]
                kind = "supersedes" if meta["op"] == "correct" else meta["type"]
                self.db.execute(
                    "INSERT INTO edges VALUES(?,?,?,?,?)",
                    (meta["scope"], src, dest, kind, ident),
                )

    def refresh(self):
        files = list(self.notes.glob("*.md"))
        stamps = {
            p: (s.st_mtime_ns, s.st_size, s.st_ino) for p in files for s in [p.stat()]
        }
        if stamps == self.stamps:
            return
        changed = {p for p in files if stamps[p] != self.stamps.get(p)}
        with self.db:
            for p in (self.stamps.keys() - stamps.keys()) | changed:
                for row in self.db.execute(
                    "SELECT id FROM notes WHERE path=?", (p.name,)
                ).fetchall():
                    self.db.execute(
                        "DELETE FROM chunks WHERE event IN (SELECT id FROM events WHERE json_extract(data,'$.note_id')=?)",
                        (row[0],),
                    )
                self.db.execute("DELETE FROM stamps WHERE path=?", (p.name,))
                self.db.execute("DELETE FROM notes WHERE path=?", (p.name,))
            for p in changed:
                meta, body, rev = parse(p)
                self.db.execute(
                    "INSERT INTO stamps VALUES(?,?,?,?)", (p.name, *stamps[p])
                )
                note_id = meta["note_id"]
                old = self.db.execute(
                    "SELECT path FROM notes WHERE id=?", (note_id,)
                ).fetchone()
                if old and old[0] != p.name:
                    raise ValueError("Duplicate note ID")
                self.db.execute(
                    "INSERT OR REPLACE INTO notes VALUES(?,?,?)", (note_id, p.name, rev)
                )
                row = self.db.execute(
                    "SELECT id,data FROM events WHERE json_extract(data,'$.note_id')=?",
                    (note_id,),
                ).fetchone()
                if not row:
                    continue
                self.db.execute("DELETE FROM chunks WHERE event=?", (row["id"],))
                fact = json.loads(row["data"]).get("fact", {})
                anchor = "note"
                for ordinal, paragraph in enumerate(re.split(r"\n\s*\n|\n(?=#)", body)):
                    if paragraph.startswith("#"):
                        anchor = paragraph.splitlines()[0].lstrip("# ").strip()[:120]
                    for start in range(0, max(1, len(paragraph)), 1600):
                        part = paragraph[start : start + 1600]
                        key = digest(encode([note_id, anchor, ordinal, start, part]))
                        terms = " ".join(str(v) for v in fact.values())
                        self.db.execute(
                            "INSERT INTO chunks VALUES(?,?,?,?,?)",
                            (row["id"], key, anchor, part, terms),
                        )
            if self.semantic:
                self.db.execute(
                    "DELETE FROM memory_vectors WHERE chunk NOT IN (SELECT chunk FROM chunks)"
                )
        self.stamps = stamps

    def row(self, scope, ident):
        row = self.db.execute(
            "SELECT * FROM events WHERE scope=? AND id=?", (scope, ident)
        ).fetchone()
        if not row:
            raise ValueError("Unknown record in this scope")
        return row

    def citation(self, row):
        meta = json.loads(row["data"])
        note = self.db.execute(
            "SELECT path,rev FROM notes WHERE id=?", (meta["note_id"],)
        ).fetchone()
        return dict(
            id=row["id"],
            revision=row["rev"],
            text=row["body"],
            fact=meta.get("fact"),
            effective_from=row["effective"],
            recorded_at=row["recorded"],
            supersedes=row["target"] if row["op"] == "correct" else None,
            note_id=meta["note_id"],
            source=meta["source"],
            path="notes/" + note["path"] if note else None,
            stale=not note or note["rev"] != meta["source"]["revision"],
        )

    def receipt(self, row):
        state = (
            self.semantic.lookup(self.db, row["scope"], None)[1]
            if self.semantic
            else "unavailable"
        )
        return dict(
            self.citation(row),
            index_status={"fts": "ready", "graph": "ready", "semantic": state},
        )

    def write(self, scope, client, op, args):
        self.refresh()  # Reject an invalid or ambiguous vault before committing an event.
        key = field(args.get("key"), 160)
        rh = digest(encode([op, args]))
        prev = self.db.execute(
            "SELECT * FROM events WHERE scope=? AND client=? AND key=?",
            (scope, client, key),
        ).fetchone()
        if prev:
            if prev["request_hash"] != rh:
                raise ValueError("Idempotency key reused for a different request")
            return self.receipt(prev)
        target = None
        if op in ("correct", "forget", "link"):
            target = self.row(scope, field(args.get("target")))
            if args.get("expected_revision") != target["rev"]:
                raise ValueError("Revision conflict")
            if self.db.execute(
                "SELECT 1 FROM events WHERE scope=? AND target=? AND op IN ('correct','forget')",
                (scope, target["id"]),
            ).fetchone():
                raise ValueError("Target already superseded")
        ident = "evt_" + uuid.uuid4().hex
        note_id = "note_" + uuid.uuid4().hex
        body = field(args.get("text", "Forgotten" if op == "forget" else ""))
        recorded = timestamp()
        effective = date.fromisoformat(
            args.get("effective_from", recorded[:10])
        ).isoformat()
        if target and op == "forget" and effective < target["effective"]:
            raise ValueError("Tombstone precedes its target")
        meta = dict(
            schema=1,
            id=ident,
            note_id=note_id,
            scope=scope,
            client=client,
            key=key,
            request_hash=rh,
            op=op,
            effective=effective,
            recorded=recorded,
        )
        if target:
            meta["target"] = target["id"]
        if op == "link":
            meta["from"] = self.row(scope, field(args.get("from")))["id"]
            if args.get("type") not in EDGES:
                raise ValueError("Unknown edge type")
            meta["type"] = args["type"]
        if "fact" in args and op in ("remember", "correct"):
            fact = args["fact"]
            meta["fact"] = {
                k: field(fact.get(k), 250) for k in ("subject", "predicate", "object")
            }
            polarity = fact.get("polarity", True)
            if type(polarity) is not bool:
                raise ValueError("polarity must be boolean")
            meta["fact"]["polarity"] = polarity
        meta["source"] = dict(
            note_id=note_id,
            anchor="note",
            revision=digest(markdown({"schema": 1, "note_id": note_id}, body)),
        )
        if args.get("source"):
            meta["source"]["label"] = field(args["source"], 500)
        event = markdown(meta, body)
        durable(self.journal / (ident + ".md"), event)
        try:
            self.apply(meta, body, digest(event))
            self.refresh()
        except Exception:
            # Stop accepting writes until replay has repaired this durable event.
            self.broken = True
            raise
        return self.receipt(self.row(scope, ident))

    def read(self, scope, op, args, *, refresh=True):
        if refresh:
            self.refresh()
        if op == "get":
            row = self.row(scope, field(args.get("id")))
            if args.get("revision") and args["revision"] != row["rev"]:
                raise ValueError("Unknown revision")
            citation = self.citation(row)
            if args.get("current_source") and citation["path"]:
                note_path = self.notes / Path(citation["path"]).name
                meta, text, revision = parse(note_path)
                if meta["note_id"] != citation["note_id"]:
                    raise ValueError("Source changed during lookup")
                citation["current_source"] = {
                    "text": text[:32000],
                    "revision": revision,
                }
            return citation
        effective = date.fromisoformat(args.get("as_of", timestamp()[:10])).isoformat()
        known = known_time(args.get("known_at", timestamp()))
        limit = max(1, min(50, int(args.get("limit", 10))))
        valid = """e.scope=? AND e.effective<=? AND e.recorded<=? AND e.op!='forget'
          AND NOT EXISTS(SELECT 1 FROM events x WHERE x.scope=e.scope AND x.target=e.id
            AND x.op IN ('correct','forget') AND x.effective<=? AND x.recorded<=?)"""
        params = (scope, effective, known, effective, known)
        if op == "recent":
            rows = self.db.execute(
                "SELECT e.* FROM events e WHERE "
                + valid
                + " AND e.op IN ('remember','correct') ORDER BY e.recorded DESC LIMIT ?",
                (*params, limit),
            )
            return {"results": [self.citation(r) for r in rows]}
        if op == "recall":
            query = field(args.get("query"), 500)
            words = re.findall(r"\w+", query)[:32]
            matches = []
            if words:
                sql = (
                    "SELECT e.*,chunks.chunk,chunks.anchor,chunks.body AS excerpt FROM chunks "
                    "JOIN events e ON e.id=chunks.event WHERE chunks MATCH ? AND "
                    + valid
                    + " ORDER BY bm25(chunks) LIMIT 200"
                )
                seen = set()
                for r in self.db.execute(
                    sql, (" AND ".join('"' + w + '"' for w in words), *params)
                ):
                    if r["id"] not in seen:
                        seen.add(r["id"])
                        matches.append(
                            dict(
                                self.citation(r),
                                chunk=r["chunk"],
                                anchor=r["anchor"],
                                excerpt=r["excerpt"][:650],
                            )
                        )
                    if len(matches) >= limit:
                        break
            lexical_ranks = {r["id"]: i for i, r in enumerate(matches, 1)}
            for hit in matches:
                hit["matched_by"] = ["words"]
            semantic_state = "unavailable"
            if self.semantic:
                vector, semantic_state = self.semantic.lookup(self.db, scope, query)
                if vector is not None:
                    rows = self.semantic.candidates(
                        self.db, scope, vector, valid, params, max(50, limit * 4)
                    )
                    hits = {r["id"]: r for r in matches}
                    semantic_ranks = {}
                    for row in rows:
                        ident = row["id"]
                        if ident in semantic_ranks:
                            continue
                        semantic_ranks[ident] = len(semantic_ranks) + 1
                        if ident not in hits:
                            hits[ident] = dict(
                                self.citation(row),
                                chunk=row["chunk"],
                                anchor=row["anchor"],
                                excerpt=row["excerpt"][:650],
                                matched_by=[],
                            )
                        hits[ident]["matched_by"].append("meaning")
                        hits[ident]["similarity"] = round(row["similarity"], 4)

                    def fused(hit):
                        return sum(
                            1 / (60 + ranks[hit["id"]])
                            for ranks in (lexical_ranks, semantic_ranks)
                            if hit["id"] in ranks
                        )

                    matches = sorted(hits.values(), key=fused, reverse=True)[:limit]
            conflict = False
            for m in matches.copy():
                f = m["fact"]
                if not f:
                    continue
                sql = (
                    "SELECT e.* FROM events e WHERE "
                    + valid
                    + " AND json_extract(data,'$.fact.subject')=? AND json_extract(data,'$.fact.predicate')=?"
                    " AND json_extract(data,'$.fact.object')=? AND json_extract(data,'$.fact.polarity')=? LIMIT 1"
                )
                other = self.db.execute(
                    sql,
                    (
                        *params,
                        f["subject"],
                        f["predicate"],
                        f["object"],
                        not f["polarity"],
                    ),
                ).fetchone()
                if other:
                    conflict = True
                    m["conflicts_with"] = other["id"]
            for hit in matches:
                graph = self.read(
                    scope,
                    "neighborhood",
                    dict(
                        id=hit["id"], depth=1, limit=8, as_of=effective, known_at=known
                    ),
                    refresh=False,
                )
                hit["paths"] = graph["edges"]
            return dict(
                status="conflict" if conflict else "found" if matches else "unknown",
                results=matches,
                lexical=True,
                semantic=semantic_state,
                semantic_pending=semantic_state == "pending",
                degraded=(
                    ["semantic_unavailable"] if semantic_state == "unavailable" else []
                )
                + ["archive_unavailable"],
                archive_available=False,
            )
        if op == "neighborhood":
            seed = self.row(scope, field(args.get("id")))
            depth = max(0, min(2, int(args.get("depth", 1))))
            history = args.get("history") is True

            def visible(row):
                if row["effective"] > effective or row["recorded"] > known:
                    return False
                return history or bool(
                    self.db.execute(
                        "SELECT 1 FROM events e WHERE " + valid + " AND e.id=?",
                        (*params, row["id"]),
                    ).fetchone()
                )

            if not visible(seed):
                return dict(nodes=[], edges=[])
            queue = deque([(seed["id"], 0)])
            nodes = {seed["id"]: self.citation(seed)}
            edges = {}
            kinds = args.get("types", list(EDGES))
            if not isinstance(kinds, list) or not set(kinds) <= EDGES:
                raise ValueError("Unknown edge filter")
            while queue:
                current, level = queue.popleft()
                if level == depth:
                    continue
                for edge in self.db.execute(
                    "SELECT * FROM edges WHERE scope=? AND (src=? OR dst=?) ORDER BY event",
                    (scope, current, current),
                ):
                    if edge["kind"] not in kinds or not visible(
                        self.row(scope, edge["event"])
                    ):
                        continue
                    other = edge["dst"] if current == edge["src"] else edge["src"]
                    row = self.row(scope, other)
                    if not visible(row) or (other not in nodes and len(nodes) >= limit):
                        continue
                    if other not in nodes:
                        nodes[other] = self.citation(row)
                        queue.append((other, level + 1))
                    edges[edge["event"]] = dict(
                        source=edge["src"],
                        target=edge["dst"],
                        type=edge["kind"],
                        evidence=edge["event"],
                    )
            return dict(nodes=list(nodes.values()), edges=list(edges.values()))
        raise ValueError("Unknown read operation")
