"""Studio embeddings and local, crash-safe LEANN IVF search segments."""
import studio_api as studio
from contextlib import closing
from functools import lru_cache
import json
import math
from pathlib import Path
import shutil
import sqlite3
import subprocess
import tempfile
import threading
import sys
from launcher_files import MEDIA_KINDS, RESERVE, archive_description, kind as file_kind, words
from launcher_media import MediaDeferred, describe, media_samples
from launcher_jobs import background_thread, batch_rest, user_active
from itertools import islice
import time
from xml.etree import ElementTree
from zipfile import ZipFile

DIM = 256
BLOCK = 8192
MODEL = "unsloth/embeddinggemma-2"
SEARCH_MODEL_REV = "c8f89cc7ecb4ba5122cd15fdd487422b2b487daf"


def offsets(length, width, count):
    n = min(count, max(1, math.ceil(length / width)))
    return [int(i * max(0, length - width) / max(1, n - 1)) for i in range(n)]


def text_samples(path):
    with path.open("rb") as stream:
        for pos in offsets(path.stat().st_size, 1800, 8):
            stream.seek(pos)
            data = stream.read(1800)
            if b"\0" not in data:
                yield data.decode("utf-8", "replace")


def doc_samples(path, render_scans=True):
    ext = path.suffix.lower()
    if ext == ".pdf":
        from pypdf import PdfReader
        with path.open("rb") as stream:
            pdf = PdfReader(stream, strict=False)
            for i in offsets(len(pdf.pages), 1, 8):
                page = pdf.pages[i].extract_text(extraction_mode="plain") or ""
                if page.strip():
                    yield page[:2400]
                elif render_scans:
                    import pypdfium2 as pdfium
                    with pdfium.PdfDocument(str(path)) as rendered:
                        sheet = rendered[i]
                        scale = 768 / max(sheet.get_size())
                        image = sheet.render(scale=scale).to_pil().convert("RGB")
                        yield {"image":image}, f"Page {i + 1}"
    elif ext == ".xlsx":
        from openpyxl import load_workbook
        from itertools import islice
        book = load_workbook(path, read_only=True, data_only=True)
        try:
            for sheet in book.worksheets[:8]:
                values = (" ".join(str(cell) for cell in row if cell is not None)
                          for row in islice(sheet.values, 60))
                yield sheet.title + " " + " ".join(values)[:2200]
        finally:
            book.close()
    elif ext == ".rtf":
        data = subprocess.run(["/usr/bin/textutil","-convert","txt","-stdout",str(path)],
                              stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=10, check=True).stdout
        yield data[:12000].decode("utf-8","replace")
    else:
        with ZipFile(path) as archive:
            members = [n for n in archive.namelist() if n in {"word/document.xml","content.xml"}
                       or (n.startswith("ppt/slides/slide") and n.endswith(".xml") and "/_rels/" not in n)]
            for i in offsets(len(members),1,8) if members else ():
                member = archive.getinfo(members[i])
                if member.file_size > 16_000_000:
                    continue
                node = ElementTree.fromstring(archive.read(member))
                text = " ".join(node.itertext())
                for pos in offsets(len(text),1800,8):
                    yield text[pos:pos + 1800]


def inputs(path, kind, render_scans=True):
    size = path.stat().st_size
    if file_kind(path, size) != kind:
        return
    if kind == "archive":
        description = archive_description(path,size)
        yield words(path.name) + " | " + description, description
    elif kind in {"text", "document"}:
        samples = text_samples(path) if kind == "text" else doc_samples(path, render_scans=render_scans)
        for sample in samples:
            if isinstance(sample,tuple):
                yield sample
            elif body := " ".join(sample.split()):
                yield "title: " + path.stem + " | text: " + body, body[:220]


class Embeddings:
    def __init__(self, catalog, model_dir):
        self.catalog, self.model_dir = catalog, model_dir
        self.model = None
        self.retry_after = 0
        self.identity = None
        self.lock = threading.Lock()
        self.load_lock = threading.Lock()
        self.querying = threading.Event()
        self.paused = threading.Event()
        self.phase = "starting"
        self.readers = {}
        self.reader_lock = threading.Lock()

    def load(self):
        # The existing index uses a specific embedding space. Never mix it with
        # Studio's default BGE model or silently send documents to a saved provider.
        with self.load_lock:
            if self.model is not None:
                return
            if time.monotonic() < self.retry_after:
                raise studio.StudioError("EmbeddingGemma is unavailable in Studio.")
            try:
                status = studio.request("/api/settings/embedding-model", owner=True, timeout=3)
                model = status.get("embedding_model")
                if model not in (MODEL, str(self.model_dir)):
                    raise studio.StudioError("Select the local EmbeddingGemma 2 model in Unsloth Studio.")
                self.identity = self.check_index(model)
                self.model = model
            except (OSError, ValueError, studio.StudioError):
                self.model = None
                self.retry_after = time.monotonic() + 120
                raise

    def check_index(self, model):
        import numpy as np
        marker = self.catalog.store / "studio-embedding-identity"
        # A GGUF of the same named model may still pool or project differently.
        # Compare short, untruncated excerpts at several offsets before adopting it.
        with closing(self.catalog.connect()) as db:
            last = db.execute("SELECT coalesce(max(id),0) FROM parts").fetchone()[0]
            samples = []
            if last and not marker.exists():
                for start in range(0,last,max(1,(last+7)//8)):
                    row=db.execute("""SELECT f.path,p.excerpt,p.vector FROM parts p JOIN files f ON f.id=p.file_id
                        WHERE p.id>? AND f.kind='text' AND length(p.excerpt) BETWEEN 30 AND 195
                        AND length(p.vector)=? LIMIT 1""",(start,DIM*2)).fetchone()
                    if row: samples.append(row)
                if not samples: raise studio.StudioError("Could not validate the existing index against Studio.")
        texts = ["title: "+Path(path).stem+" | text: "+excerpt for path,excerpt,_ in samples]
        identity, vectors = self.remote_vectors(model,texts or ["embedding compatibility check"])
        for row,vector in zip(samples,vectors):
            original=np.frombuffer(row[2],dtype=np.float16).astype(np.float32)
            similarity=float(original @ vector / max(1e-12,float(np.linalg.norm(original))))
            if not math.isfinite(similarity) or similarity < .99:
                raise studio.StudioError("Studio embeddings differ from the existing index.")
        try:
            with marker.open("x") as file: file.write(identity)
        except FileExistsError:
            if marker.read_text()!=identity: raise studio.StudioError("The Studio embedding backend has changed.")
        return identity

    @staticmethod
    def remote_vectors(model, samples):
        import numpy as np
        result=studio.request("/v1/embeddings",{"model":model,"input":samples,"encoding_format":"float"},timeout=30)
        identity=result.get("model","")
        if model.casefold() not in identity.casefold():
            raise studio.StudioError("Studio returned a different embedding model.")
        rows=sorted(result["data"],key=lambda row:row["index"])
        if [row["index"] for row in rows] != list(range(len(samples))):
            raise studio.StudioError("Studio returned incomplete embeddings.")
        vectors=np.array([row["embedding"][:DIM] for row in rows],dtype=np.float32)
        if vectors.shape!=(len(samples),DIM) or not np.isfinite(vectors).all():
            raise studio.StudioError("Invalid Studio embedding dimensions.")
        norms=np.linalg.norm(vectors,axis=1,keepdims=True)
        if (norms<=0).any(): raise studio.StudioError("Studio returned an empty embedding.")
        return identity,np.ascontiguousarray(vectors/norms)

    def encode(self, samples, query=False):
        if self.model is None: self.load()
        if not all(isinstance(item,str) for item in samples):
            raise ValueError("Studio's configured embedding route requires text.")
        batch=["task: search result | query: "+item if query else item for item in samples]
        with self.lock:
            identity,vectors=self.remote_vectors(self.model,batch)
        if identity!=self.identity: raise studio.StudioError("Studio embedding identity changed.")
        return vectors

    def wait_for_background(self):
        while True:
            if self.paused.is_set():
                self.phase = "dictation"
            elif self.querying.is_set():
                self.phase = "search"
            else:
                active = user_active()
                self.phase = "background" if active else "indexing"
                return active
            time.sleep(.35)

    def index_file(self, row, background=False):
        path = Path(row["path"])
        if not self.catalog.live(path):
            raise FileNotFoundError()
        media = row["kind"] in MEDIA_KINDS
        samples = (
            media_samples(path, row["kind"])
            if media else inputs(path, row["kind"], render_scans=False)
        )
        parts = []
        while True:
            active = background and self.wait_for_background()
            start = time.monotonic()
            batch = list(islice(samples, 1 if active or media else 2))
            if not batch:
                break
            if background:
                active = self.wait_for_background()
            if media:
                content, timestamp = batch[0]
                caption = describe(content, allow_load=not active)
                if not caption:
                    continue
                label = f"{timestamp} · {caption}" if timestamp else caption
                batch = [("title: none | text: " + caption, label)]
            vectors = self.encode([value for value, _ in batch])
            parts.extend((label, vec.astype("float16").tobytes()) for (_, label), vec in zip(batch, vectors))
            if background:
                time.sleep(batch_rest(time.monotonic() - start, user_active()))
        current = path.stat()
        if (row["mtime"],row["size"]) != (current.st_mtime_ns,current.st_size):
            with closing(self.catalog.connect()) as db, db:
                self.catalog.record(db,path,current)
            return
        with closing(self.catalog.connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            still_pending = db.execute("""SELECT 1 FROM files
                WHERE id=? AND path=? AND mtime=? AND size=? AND kind=? AND state='pending'""",
                (row["id"], row["path"], row["mtime"], row["size"], row["kind"])).fetchone()
            if not still_pending:
                return
            db.execute("DELETE FROM parts WHERE file_id=?", (row["id"],))
            db.executemany("INSERT INTO parts(file_id,excerpt,vector) VALUES(?,?,?)",
                           ((row["id"], label, vector) for label, vector in parts))
            state = ("metadata" if row["kind"] == "archive" else "ready") if parts else "name"
            db.execute("UPDATE files SET state=?,preview=? WHERE id=?",
                       (state, parts[0][0][:250] if parts else "", row["id"]))

    def publish(self, db, block, last):
        import numpy as np
        import faiss
        from search_clusters import e_means
        from leann_backend_ivf import add_vectors
        faiss.omp_set_num_threads(1)  # Limit the background builder's OpenMP team.
        rows = db.execute("SELECT id,vector FROM parts WHERE id BETWEEN ? AND ? ORDER BY id",
                          (block*BLOCK+1,last)).fetchall()
        if not rows:
            return
        ids = [str(row[0]) for row in rows]
        vectors = np.stack([np.frombuffer(row[1],dtype=np.float16) for row in rows]).astype(np.float32)
        groups = max(1, min(96, len(rows)//32))
        stage = Path(tempfile.mkdtemp(prefix=".building-",dir=self.catalog.store))
        final = self.catalog.store / f"ivf-{block}-{last}"
        try:
            path = str(stage / "files.leann")
            faiss.normalize_L2(vectors)
            centroids = e_means(vectors, groups)
            # A populated coarse quantizer makes IVF ready for insertion without Faiss training.
            quantizer = faiss.IndexFlatIP(DIM)
            quantizer.add(centroids)
            index = faiss.IndexIVFFlat(quantizer, DIM, groups, faiss.METRIC_INNER_PRODUCT)
            if not index.is_trained:
                raise RuntimeError("Faiss rejected the supplied search centroids")
            index.set_direct_map_type(faiss.DirectMap.Hashtable)
            faiss.write_index(index, str(stage / "files.index"))
            add_vectors(path,vectors,ids)
            (stage/"files.leann.meta.json").write_text(json.dumps({"dimensions":DIM,"embedding_model":MODEL,
                "revision":SEARCH_MODEL_REV,"backend_name":"ivf","backend_kwargs":{"distance_metric":"cosine"},
                "trainer":"e-means" if groups>1 else "single list"}))
            with self.reader_lock:
                previous = db.execute("SELECT last_id FROM segments WHERE block=?", (block,)).fetchone()
                if final.exists():  # Previous process exited between rename and database commit.
                    shutil.rmtree(final)
                stage.rename(final)
                with db:
                    db.execute("INSERT OR REPLACE INTO segments VALUES(?,?)",(block,last))
                self.readers.pop(block,None)
                if previous and previous[0] != last:
                    shutil.rmtree(self.catalog.store/f"ivf-{block}-{previous[0]}",ignore_errors=True)
        finally:
            shutil.rmtree(stage,ignore_errors=True)

    def flush(self, db, force=False, background=False):
        last = db.execute("SELECT max(last_id) FROM segments").fetchone()[0] or 0
        tail = db.execute("SELECT max(id) FROM parts").fetchone()[0] or 0
        if tail <= last or (not force and last and tail-last < min(512,max(24,last//2))):
            return
        for block in range(last//BLOCK,(tail-1)//BLOCK+1):
            if background:
                self.wait_for_background()
                self.phase = "publishing"
            self.publish(db,block,min((block+1)*BLOCK,tail))

    def run(self):
        background_thread()
        while True:
            try:
                self.index_pending()
            except sqlite3.OperationalError as exc:
                self.phase = "retrying"
                name = getattr(exc, "sqlite_errorname", type(exc).__name__)
                print(f"Launcher: content index {name}; retrying", file=sys.stderr)
                time.sleep(5)
            except Exception as exc:
                self.phase = "unavailable"
                print(f"Launcher: content index {type(exc).__name__}", file=sys.stderr)
                return

    def index_pending(self):
        with closing(self.catalog.connect()) as db:
            media_retry_at = 0
            while True:
                if shutil.disk_usage(self.catalog.store).free < RESERVE:
                    self.phase = "low_disk"
                    time.sleep(30)
                    continue
                media_delayed = time.monotonic() < media_retry_at
                row = self.catalog.next_pending(db, skip_media=media_delayed)
                if row is None:
                    self.flush(db,force=True,background=True)
                    if media_delayed and self.catalog.next_pending(db) is not None:
                        self.phase = "media_wait"
                    elif self.catalog.scan_complete and not self.catalog.scanning:
                        self.catalog.notices.finished(db)
                        self.phase = "ready"
                    else:
                        self.phase = "scanning"
                    time.sleep(2)
                    continue
                self.wait_for_background()
                if self.model is None:
                    self.phase = "loading"
                    try:
                        self.load()
                    except (studio.StudioError,OSError,ValueError):
                        self.phase = "no_model"
                        time.sleep(5)
                        continue
                try:
                    self.index_file(row,background=True)
                except MediaDeferred:
                    media_retry_at = time.monotonic() + 30
                    self.phase = "media_wait"
                    continue
                except studio.StudioError:
                    self.model=None
                    self.retry_after=time.monotonic()+120
                    self.phase="no_model"
                    continue
                except sqlite3.Error:
                    raise  # The file stays queued when its database write fails.
                except Exception as exc:
                    # Keep the filename searchable when independent parsers/codecs fail.
                    with db:
                        db.execute("""UPDATE files SET state='failed' WHERE id=? AND path=? AND mtime=? AND size=?
                            AND state='pending'""",(row["id"],row["path"],row["mtime"],row["size"]))
                    print(f"File decoder: {type(exc).__name__}",file=sys.stderr)
                self.flush(db,background=True)

    @lru_cache(maxsize=32)
    def query_vector(self, query):
        return self.encode([query],True)

    def search(self, query, limit):
        with closing(self.catalog.connect()) as db:
            if not db.execute("SELECT 1 FROM parts LIMIT 1").fetchone():
                return []
            self.querying.set()
            try:
                if self.model is None:
                    self.load()
                from leann_backend_ivf import IVFSearcher
                vector = self.query_vector(query)
            except (studio.StudioError,OSError,ValueError):
                return []
            finally:
                self.querying.clear()
            scores = []
            with self.reader_lock:
                published = 0
                for block,last in db.execute("SELECT block,last_id FROM segments"):
                    published = max(published,last)
                    if block not in self.readers or self.readers[block][0] != last:
                        path = self.catalog.store / f"ivf-{block}-{last}" / "files.leann"
                        self.readers[block] = (last,IVFSearcher(str(path),enable_warmup=False))
                    hits = self.readers[block][1].search(vector,top_k=limit*4)
                    scores.extend((float(s),int(i)) for s,i in zip(hits["distances"][0],hits["labels"][0])
                                  if i != "-1")
            # New vectors are already durable. Search the small unpublished tail
            # directly so a file is findable before the next IVF training batch.
            import numpy as np
            for part_id, packed in db.execute("SELECT id,vector FROM parts WHERE id>?", (published,)):
                embedding = np.frombuffer(packed,dtype=np.float16).astype(np.float32)
                norm = np.linalg.norm(embedding)
                if norm:
                    scores.append((float(embedding @ vector[0] / norm),part_id))
            rows, seen = [], set()
            for score, ident in sorted(scores,reverse=True):
                row = db.execute("""SELECT f.id,f.path,f.name,f.kind,f.size,p.excerpt AS preview
                            FROM parts p JOIN files f ON f.id=p.file_id WHERE p.id=?""",(ident,)).fetchone()
                if row and row["id"] not in seen and self.catalog.live(Path(row["path"])):
                    seen.add(row["id"])
                    rows.append(dict(row))
                    if len(rows) == limit:
                        break
            return rows
