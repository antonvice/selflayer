"""Selflayer's local file catalogue. No file contents leave this process."""
from launcher_jobs import background_thread
from launcher_notices import IndexNotices
from collections import deque
from contextlib import closing
import os
from pathlib import Path
import re
import sqlite3
import stat
import shutil
import time
import subprocess
import threading
import unicodedata

TEXT = set("txt md rst org log csv tsv json yaml yml toml xml html css scss js jsx ts tsx py rb rs swift c h cpp hpp m mm sh zsh fish sql go java kt lua vue svelte ini tex ipynb".split())
IMAGE = set("jpg jpeg png webp bmp gif tif tiff heic heif avif".split())
AUDIO = set("wav mp3 m4a aac flac ogg opus aiff aif caf".split())
VIDEO = set("mp4 mov mkv webm m4v avi".split())
DOCUMENT = {"pdf", "docx", "pptx", "odt", "rtf", "xlsx"}
ARCHIVE = set("zip zipx 7z rar tar tgz tbz tbz2 txz tzst gz gzip bz2 xz zst lz4 cab jar war whl apk ipa xip dmg iso pkg".split())
GENERATED = {"package-lock.json", "npm-shrinkwrap.json"}
MEDIA_KINDS = ("image", "audio", "video")
MAX_TEXT_BYTES = 32 * 1024**2
MAX_DOCUMENT_BYTES = 128_000_000
SKIP = {"Library", "node_modules", "target", "venv", "__pycache__", "DerivedData", "Pods", "site-packages", "credentials", "secrets"}
BUNDLES = (".app", ".framework", ".bundle", ".photoslibrary", ".photolibrary", ".xcodeproj", ".xcworkspace")
SENSITIVE = {"credentials.json", "secrets.json", "config.env", "id_rsa", "id_ed25519"}
RESERVE = 3 * 1024**3
PRIORITY = {"Desktop": 0, "Documents": 1, "Downloads": 2, "Pictures": 3, "Movies": 4, "Music": 5}


def kind(path, size=0):
    ext = path.suffix.lower()[1:]
    filename = path.name.lower()
    if ext in ARCHIVE:
        return "archive"
    if filename in GENERATED or filename.endswith((".min.js", ".min.css")):
        return "file"
    if ext in TEXT or filename in {"readme", "makefile", "dockerfile", "license"}:
        return "text" if size <= MAX_TEXT_BYTES else "file"
    if size > MAX_DOCUMENT_BYTES and (ext in DOCUMENT or ext in IMAGE):
        return "file"
    for name, types in (("image", IMAGE), ("audio", AUDIO),
                        ("video", VIDEO), ("document", DOCUMENT)):
        if ext in types:
            return name
    return "file"


def allowed_name(name):
    return not (name.startswith(".") or name in SKIP or name.lower() in SENSITIVE
                or name.lower().endswith(BUNDLES + (".pem", ".key", ".p12", ".pfx", ".env")))


def words(name):
    return unicodedata.normalize("NFKC", re.sub(r"([a-z])([A-Z])", r"\1 \2", name))


def archive_description(path, size):
    ext = path.suffix[1:].upper()
    category = {"DMG":"disk image", "ISO":"disk image", "PKG":"installer package"}.get(ext,"archive")
    return f"{ext} {category} · {path.parent.name} · {size:,} bytes"


def initial_state(media, size, offline):
    if offline:
        return "offline"
    return "pending" if media != "file" and (size or media == "archive") else "name"


class Catalog:
    def __init__(self, store, roots):
        self.store, self.roots = store, tuple(roots)
        store.mkdir(mode=0o700, parents=True, exist_ok=True)
        self.path = store / "files.sqlite3"
        self.scanning = True
        self.scan_complete = False
        self.notices = IndexNotices()
        with closing(self.connect()) as db:
            db.executescript("""
                PRAGMA journal_mode=WAL;
                CREATE TABLE IF NOT EXISTS files(
                    id INTEGER PRIMARY KEY AUTOINCREMENT, path TEXT NOT NULL UNIQUE, name TEXT NOT NULL,
                    mtime INTEGER NOT NULL, size INTEGER NOT NULL, kind TEXT NOT NULL,
                    state TEXT NOT NULL, preview TEXT NOT NULL DEFAULT '');
                CREATE INDEX IF NOT EXISTS queue ON files(state,id);
                CREATE VIRTUAL TABLE IF NOT EXISTS names USING fts5(name,words,tokenize='unicode61');
                CREATE TRIGGER IF NOT EXISTS delname AFTER DELETE ON files BEGIN
                    DELETE FROM names WHERE rowid=old.id;
                END;
                CREATE TABLE IF NOT EXISTS parts(id INTEGER PRIMARY KEY AUTOINCREMENT,
                    file_id INTEGER NOT NULL REFERENCES files(id) ON DELETE CASCADE,
                    excerpt TEXT NOT NULL, vector BLOB NOT NULL);
                CREATE INDEX IF NOT EXISTS by_file ON parts(file_id);
                CREATE TABLE IF NOT EXISTS recent_files(file_id INTEGER PRIMARY KEY REFERENCES files(id) ON DELETE CASCADE);
                CREATE TRIGGER IF NOT EXISTS recent_finished AFTER UPDATE OF state ON files
                    WHEN new.state!='pending' BEGIN DELETE FROM recent_files WHERE file_id=new.id; END;
                CREATE TABLE IF NOT EXISTS segments(block INTEGER PRIMARY KEY, last_id INTEGER NOT NULL);
            """)

            # Install and populate atomically when opening a pre-progress catalogue.
            # Subsequent reads touch only a handful of counters, even for millions of files.
            with db:
                db.execute("BEGIN IMMEDIATE")
                if not db.execute("SELECT 1 FROM sqlite_master WHERE name='file_counts'").fetchone():
                    db.execute("CREATE TABLE file_counts(state TEXT PRIMARY KEY, n INTEGER NOT NULL)")
                    db.execute("INSERT INTO file_counts SELECT state,count(*) FROM files GROUP BY state")
                    increment = ("INSERT INTO file_counts VALUES(new.state,1) "
                                 "ON CONFLICT(state) DO UPDATE SET n=n+1;")
                    decrement = "UPDATE file_counts SET n=n-1 WHERE state=old.state;"
                    db.execute(f"CREATE TRIGGER files_added AFTER INSERT ON files BEGIN {increment} END")
                    db.execute(f"CREATE TRIGGER files_removed AFTER DELETE ON files BEGIN {decrement} END")
                    db.execute(f"CREATE TRIGGER files_changed AFTER UPDATE OF state ON files "
                               f"WHEN old.state<>new.state BEGIN {decrement} {increment} END")
                self.notices.install(db)
        self.watching = False
        self.revision = 0

    def counts(self):
        with closing(self.connect()) as db:
            return dict(db.execute("SELECT state,n FROM file_counts"))

    def connect(self):
        db = sqlite3.connect(self.path, timeout=8)
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys=ON")
        db.execute("PRAGMA synchronous=NORMAL")
        return db

    def allowed(self, path):
        return any(path.is_relative_to(root) and all(allowed_name(s) for s in path.relative_to(root).parts)
                   for root in self.roots)

    @staticmethod
    def classify(db, row, path, media):
        preview = archive_description(path,row["size"]) if media == "archive" else ""
        state = initial_state(media,row["size"],row["state"] == "offline")
        # Keep the selection ID when only the policy changed. Old content hits
        # are discarded by the same live parts lookup used for a deleted file.
        db.execute("DELETE FROM parts WHERE file_id=?", (row["id"],))
        db.execute("UPDATE files SET kind=?,state=?,preview=? WHERE id=?", (media,state,preview,row["id"]))
        db.execute("UPDATE names SET words=? WHERE rowid=?", ((words(path.stem)+" "+preview).strip(),row["id"]))

    def migrate_policy(self):
        # Runs once on the writer. Short transactions leave live filename search available.
        with closing(self.connect()) as db:
            version = db.execute("PRAGMA user_version").fetchone()[0]
            if version < 1:
                last = 0
                while rows := db.execute(
                    "SELECT id,path,size,kind,state FROM files WHERE id>? ORDER BY id LIMIT 2048", (last,)
                ).fetchall():
                    with db:
                        for row in rows:
                            path = Path(row["path"])
                            media = kind(path, row["size"])
                            if media != row["kind"]:
                                self.classify(db, row, path, media)
                    last = rows[-1]["id"]
            if version < 2:
                with db:
                    db.execute("""UPDATE files SET state='pending'
                        WHERE state IN ('metadata','failed') AND size>0 AND kind IN (?,?,?)""", MEDIA_KINDS)
                    db.execute("PRAGMA user_version=2")

    def record(self, db, path, info, recent=False):
        previous = db.execute("SELECT id,mtime,size,state,kind FROM files WHERE path=?", (str(path),)).fetchone()
        offline = bool(getattr(info, "st_flags", 0) & 0x40000000)  # UF_DATALESS
        media = kind(path,info.st_size)
        if previous and (previous["mtime"], previous["size"], previous["state"] == "offline") == (
                info.st_mtime_ns, info.st_size, offline):
            if previous["kind"] != media:
                self.classify(db,previous,path,media)
            if recent:
                db.execute("INSERT OR IGNORE INTO recent_files SELECT id FROM files WHERE id=? AND state='pending'",
                           (previous["id"],))
            return
        if not db.in_transaction:
            # A scan, a watcher and a Spotlight lookup can all discover this path at once.
            # Recheck under the writer lock before replacing it or counting a new file.
            db.execute("BEGIN IMMEDIATE")
            return self.record(db,path,info,recent)
        if previous:
            db.execute("DELETE FROM files WHERE id=?", (previous["id"],))
        state = initial_state(media,info.st_size,offline)
        preview = archive_description(path,info.st_size) if media == "archive" else ""
        ident = db.execute("INSERT INTO files(path,name,mtime,size,kind,state,preview) VALUES(?,?,?,?,?,?,?)",
                           (str(path), path.name, info.st_mtime_ns, info.st_size, media, state, preview)).lastrowid
        db.execute("INSERT INTO names(rowid,name,words) VALUES(?,?,?)",
                   (ident, path.name, (words(path.stem)+" "+preview).strip()))
        if recent and state=="pending":
            db.execute("INSERT INTO recent_files VALUES(?)",(ident,))
        if previous is None and state=="pending":
            self.notices.added(db,recent)

    def crawl(self, roots, deferred, recent=False):
        background_thread()
        folders = deque(roots)
        with closing(self.connect()) as db:
            while folders:
                while shutil.disk_usage(self.store).free < RESERVE:
                    time.sleep(30)
                folder = folders.popleft()
                try:
                    with os.scandir(folder) as contents:
                        entries = sorted(contents, key=lambda e: PRIORITY.get(e.name, 6)) if folder in self.roots else contents
                        batch = []
                        for entry in entries:
                            if not allowed_name(entry.name):
                                continue
                            try:
                                info = entry.stat(follow_symlinks=False)
                            except OSError:
                                continue
                            if stat.S_ISDIR(info.st_mode):
                                subdir = Path(entry.path)
                                if subdir not in deferred:
                                    folders.append(subdir)
                            elif stat.S_ISREG(info.st_mode):
                                batch.append((Path(entry.path), info))
                            if len(batch) == 128:
                                self.record_batch(db, batch, recent)
                                batch.clear()
                        self.record_batch(db, batch, recent)
                except OSError:
                    continue

    def record_batch(self, db, batch, recent):
        with db:
            for path, details in batch:
                self.record(db, path, details, recent)
        if batch:
            time.sleep(0.012)  # yield the writer and disk between discovery batches

    def scan(self):
        self.scanning = True
        self.scan_complete = False
        try:
            # A File Provider permission sheet can block scandir. The home crawl
            # and live queries keep working while macOS waits for that decision.
            from concurrent.futures import ThreadPoolExecutor
            home = Path.home()
            protected = [home/name for name in ("Desktop","Documents","Downloads")] if home in self.roots else []
            groups = []
            for root in self.roots:
                groups.append(([root], set(protected) if root==home else set()))
                if root==home:
                    groups.extend(([folder],set()) for folder in protected if not folder.is_symlink())
            with ThreadPoolExecutor(min(6,len(groups))) as pool:
                jobs = [pool.submit(self.crawl, folders, deferred) for folders,deferred in groups]
                for job in jobs:
                    job.result()
            with closing(self.connect()) as db:
                last = 0
                while rows := db.execute("SELECT id,path FROM files WHERE id>? ORDER BY id LIMIT 512",(last,)).fetchall():
                    missing = []
                    for row in rows:
                        path=Path(row["path"])
                        try:
                            if not self.allowed(path) or not stat.S_ISREG(path.lstat().st_mode):
                                missing.append(row["id"])
                        except (FileNotFoundError,NotADirectoryError):
                            missing.append(row["id"])
                        except OSError:
                            pass  # A temporarily inaccessible folder keeps its last catalogue entry.
                    last = rows[-1]["id"]
                    with db:
                        db.executemany("DELETE FROM files WHERE id=?", ((ident,) for ident in missing))
                with db:
                    db.execute("UPDATE index_notice_state SET baseline=1 WHERE baseline=0")
                self.scan_complete = True
        finally:
            self.scanning = False

    @staticmethod
    def next_pending(db, skip_media=False):
        where = " AND f.kind NOT IN (?,?,?)" if skip_media else ""
        kinds = MEDIA_KINDS if skip_media else ()
        row = db.execute("SELECT f.* FROM recent_files r JOIN files f ON f.id=r.file_id "
                         "WHERE f.state='pending'" + where + " ORDER BY r.file_id LIMIT 1", kinds).fetchone()
        if row is None:
            row = db.execute("SELECT f.* FROM files f WHERE f.state='pending'" + where + " ORDER BY f.id LIMIT 1", kinds).fetchone()
        return row

    def changed(self, changes):
        """Apply the final on-disk state of a coalesced batch of FSEvents."""
        added_dirs = set()
        with closing(self.connect()) as db, db:
            # Atomic saves can deliver both remove and add for a single path.
            added = {p for event,p in changes if event==1}
            removed = {p for event,p in changes if event==3}
            for raw in sorted({p for _,p in changes}):
                path = Path(raw)
                if not self.allowed(path) or path in self.roots:
                    continue
                try:
                    info = path.lstat()
                    if path.resolve(strict=True) != path:
                        info = None
                except (FileNotFoundError, NotADirectoryError):
                    info = None
                except (OSError, RuntimeError):
                    continue
                if info is None or stat.S_ISLNK(info.st_mode):
                    # Prefix bounds treat punctuation in a filename literally.
                    db.execute("DELETE FROM files WHERE path=? OR (path>=? AND path<?)",
                               (raw,raw+"/",raw+"0"))
                elif stat.S_ISREG(info.st_mode):
                    self.record(db,path,info,recent=True)
                elif stat.S_ISDIR(info.st_mode) and (raw in added or raw in removed):
                    added_dirs.add(path)
            modified = db.total_changes > 0
        for folder in sorted(added_dirs):
            if not any(parent in added_dirs for parent in folder.parents):
                self.crawl([folder],set(),recent=True)
        if modified or added_dirs:
            self.revision += 1

    def watch(self, stop, rescan):
        """Register once per writer, independently of model loading and the full scan."""
        background_thread()
        try:
            from watchfiles import watch
        except ImportError:
            return  # A filename-only installation still gets periodic scans.
        # Watching home already includes iCloud Drive. Filter to approved index roots
        # and exclusions before touching files (including our own SQLite/WAL writes).
        roots = [r for r in self.roots if not any(p in self.roots for p in r.parents)]
        interrupted = False
        while not stop.is_set():
            try:
                live_roots = [r for r in roots if r.is_dir()]
                if not live_roots:
                    stop.wait(5)
                    continue
                events = watch(*live_roots, watch_filter=lambda _,p:self.allowed(Path(p)),
                               stop_event=stop, debounce=450, step=70, force_polling=False,
                               rust_timeout=1200, yield_on_timeout=True, ignore_permission_denied=True)
                for changes in events:
                    self.watching = True
                    if interrupted:
                        rescan.set()
                        interrupted = False
                    if changes:
                        self.changed(changes)
            except (OSError, RuntimeError, sqlite3.Error):
                interrupted = True
                stop.wait(10)
            finally:
                self.watching = False

    def live(self, path):
        try:
            return self.allowed(path) and path.resolve(strict=True) == path and path.is_file()
        except (OSError, RuntimeError):
            return False

    def spotlight(self, query):
        # Spotlight supplies names during the initial crawl and newly created files between scans.
        escaped = query.replace("\\", "\\\\").replace('"', '\\"').replace("*", "\\*").replace("?", "\\?")
        args = ["/usr/bin/mdfind", "-0"]
        for root in self.roots:
            args.extend(["-onlyin", str(root)])
        process = subprocess.Popen([*args, f'kMDItemFSName == "*{escaped}*"cd'], stdout=subprocess.PIPE,
                                   stderr=subprocess.DEVNULL)
        # Short reads and an output cap keep broad queries from materializing millions of paths.
        timer = threading.Timer(0.55, process.kill)
        timer.start()
        try:
            raw = process.stdout.read(24000)
        finally:
            timer.cancel()
            process.kill()
            process.stdout.close()
            process.wait()
        paths = [Path(os.fsdecode(p)) for p in raw.split(b"\0")[:-1]]
        with closing(self.connect()) as db, db:
            found = []
            for path in paths:
                if self.live(path):
                    try:
                        self.record(db, path, path.stat())
                        found.append(db.execute("SELECT * FROM files WHERE path=?", (str(path),)).fetchone())
                    except OSError:
                        pass

        return found

    def lookup(self, db, query, limit):
        tokens = re.findall(r"[^\W_]+", query, re.UNICODE)[:12]
        if not tokens:
            return []
        match = " AND ".join('"'+t+'"*' for t in tokens)
        return db.execute("""SELECT f.*, bm25(names,4,1) AS rank FROM names JOIN files f ON f.id=names.rowid
            WHERE names MATCH ? ORDER BY (lower(f.name)=lower(?)) DESC,
            (substr(lower(f.name),1,length(?))=lower(?)) DESC,rank,mtime DESC,id LIMIT ?""",
            (match, query, query, query, limit * 3)).fetchall()

    def lexical(self, query, limit, use_spotlight=False):
        with closing(self.connect()) as db:
            rows = self.lookup(db, query, limit)
            if use_spotlight and len(rows) < limit and len(query) >= 2 and Path("/usr/bin/mdfind").exists():
                extra = self.spotlight(query)
                rows = self.lookup(db, query, limit)
                known = {row["id"] for row in rows}
                rows.extend(r for r in extra if r and r["id"] not in known)
            return self.results(rows, limit)

    def results(self, rows, limit):
        result = []
        for row in rows:
            path = Path(row["path"])
            if not self.live(path):
                continue
            item = {k: row[k] for k in ("id", "path", "name", "kind", "size", "preview")}
            if len(result)<5 and item["kind"]=="text" and not item["preview"] and row["state"]!="offline":
                try:
                    with path.open("rb") as contents:
                        sample = contents.read(600)
                    if b"\0" not in sample:
                        item["preview"] = " ".join(sample.decode("utf-8","replace").split())[:220]
                except OSError:
                    pass
            result.append(item)
            if len(result) == limit:
                break
        return result

    def resolve_id(self, ident):
        with closing(self.connect()) as db:
            row = db.execute("SELECT path FROM files WHERE id=?", (ident,)).fetchone()
        if row and self.live(Path(row["path"])):
            return row["path"]
        raise ValueError("This file has moved or is no longer available.")
