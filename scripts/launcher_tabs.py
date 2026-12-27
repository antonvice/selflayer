"""Volatile search index for open tabs from connected, user-enabled browser profiles."""
import json
import os
from pathlib import Path
import re
import secrets
import socket
import struct
import threading
import time
from urllib.parse import urlsplit, urlunsplit

MAX_TEXT = 12000
FIRST_TAB_ID = 1 << 52  # Above file rowids and exactly representable by the webview.
MAX_FRAME = 100000
HEADER = struct.Struct("=I")  # Chromium native-messaging framing on the host architecture.


def frame(message):
    payload = json.dumps(message, ensure_ascii=False, separators=(",", ":")).encode()
    if len(payload) > MAX_FRAME:
        raise ValueError("Tab update is too large.")
    return HEADER.pack(len(payload)) + payload


def frames(source):
    while True:
        prefix = source.read(HEADER.size)
        if not prefix:
            return
        if len(prefix) != HEADER.size:
            raise ValueError("Incomplete browser frame.")
        size, = HEADER.unpack(prefix)
        if not 0 < size <= MAX_FRAME:
            raise ValueError("Invalid browser frame size.")
        data = source.read(size)
        if len(data) != size:
            raise ValueError("Incomplete tab update.")
        value = json.loads(data)
        if not isinstance(value, dict):
            raise ValueError("Invalid tab update.")
        yield value


def socket_path(index):
    import hashlib
    key = hashlib.sha256(os.fsencode(str(index.resolve()))).hexdigest()[:16]
    # macOS limits Unix socket paths to 103 bytes. Both Chrome and the app find this directory.
    return Path("/tmp") / f"whisperpunk-tabs-{os.getuid()}-{key}" / "browser.sock"


def clipped(text, maximum):
    return text.encode("utf-8")[:maximum].decode("utf-8", "ignore")


def clean_url(value):
    if not isinstance(value, str) or len(value) > 3000:
        return None
    try:
        address = urlsplit(value)
        if address.scheme in ("http", "https") and address.hostname and not (address.username or address.password):
            return urlunsplit((address.scheme, address.netloc, address.path, "", ""))
    except ValueError:
        pass
    return None


class Browser:
    def __init__(self, connection):
        self.connection = connection
        self.tabs = {}
        self.pending = {}
        self.write = threading.Lock()

    def send(self, message):
        with self.write:
            self.connection.sendall(frame(message))


class OpenTabs:
    def __init__(self):
        self.changed = threading.Condition()
        self.rows = {}
        self.revision = 0
        self.listener = None

    def update(self, browser, event):
        op, tab = event.get("op"), event.get("tab")
        if type(tab) is not int or not 0 <= tab < 2**31:
            return
        with self.changed:
            if op == "focused":
                waiter = browser.pending.get(event.get("request"))
                if waiter and waiter[0] == tab:
                    waiter[2].append(event.get("ok") is True)
                    waiter[1].set()
                return
            if op not in ("drop", "put"):
                return
            previous = browser.tabs.get(tab)
            url = clean_url(event.get("url")) if op == "put" else None
            name = event.get("name")
            body = event.get("text")
            if url and isinstance(body, str) and isinstance(name, str):
                name = clipped(name.strip() or url, 240)
                body = clipped(body.strip(), MAX_TEXT)
                if previous and (url, name, body) == self.rows[previous]["source"]:
                    return
            else:
                url = None
            if previous:
                del self.rows[browser.tabs.pop(tab)]
            if url and len(self.rows) < 1024:
                ident = FIRST_TAB_ID + secrets.randbits(52)
                while ident in self.rows:
                    ident = FIRST_TAB_ID + secrets.randbits(52)
                self.rows[ident] = dict(source=(url,name,body), browser=browser, tab=tab, vector=None, pending=True)
                browser.tabs[tab] = ident
            if previous or url:
                self.revision += 1
                self.changed.notify_all()

    def disconnect(self, browser):
        with self.changed:
            for ident in browser.tabs.values():
                self.rows.pop(ident, None)
            if browser.tabs:
                self.revision += 1
            browser.tabs.clear()
            for _, event, _ in browser.pending.values():
                event.set()
            self.changed.notify_all()

    def serve(self, index, embeddings=None):
        address = socket_path(index)
        address.parent.mkdir(mode=0o700, exist_ok=True)
        st = address.parent.lstat()
        if not address.parent.is_dir() or address.parent.is_symlink() or st.st_uid != os.getuid() or st.st_mode & 0o077:
            raise OSError("Private browser socket directory is unavailable.")
        listener = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        # The caller holds the catalog's exclusive writer lock, including during restarts.
        address.unlink(missing_ok=True)
        listener.bind(str(address))
        listener.listen(8)
        self.listener = listener
        slots = threading.BoundedSemaphore(8)
        def connected(conn):
            browser = Browser(conn)
            try:
                with conn, conn.makefile("rb") as source:
                    for message in frames(source):
                        self.update(browser, message)
            except (OSError, ValueError, UnicodeError):
                pass
            finally:
                self.disconnect(browser)
                slots.release()
        def accept():
            while True:
                try:
                    conn, _ = listener.accept()
                except OSError:
                    return
                if slots.acquire(blocking=False):
                    threading.Thread(target=connected, args=(conn,), daemon=True).start()
                else:
                    conn.close()
        threading.Thread(target=accept, daemon=True).start()
        if embeddings:
            threading.Thread(target=self.embed, args=(embeddings,), daemon=True).start()

    def embed(self, engine):
        from launcher_jobs import background_thread, batch_rest, user_active
        background_thread()
        while True:
            with self.changed:
                self.changed.wait_for(lambda: any(r["pending"] for r in self.rows.values()))
                ident = next(i for i,r in self.rows.items() if r["pending"])
                url,name,body = self.rows[ident]["source"]
            if engine.paused.is_set() or engine.querying.is_set():
                time.sleep(0.5)
                continue
            started = time.monotonic()
            try:
                if engine.model is None:
                    engine.load()
                vector = engine.encode([name + "\n" + url + "\n" + body[:3500]])[0]
            except Exception:
                vector = None  # Lexical results remain available if this document cannot be encoded.
            with self.changed:
                if ident in self.rows:  # A closed or navigated tab cannot be resurrected by a pending job.
                    self.rows[ident].update(vector=vector, pending=False)
                    if vector is not None:
                        self.revision += 1
            del url, name, body, vector
            time.sleep(batch_rest(time.monotonic()-started, user_active()))

    def search(self, query, limit=10, vector=None, asking=False):
        terms = list(dict.fromkeys(re.findall(r"[\w-]+", query.casefold())))[:24]
        if asking:
            filler = {"a","an","the","for","about","in","of","on","is","at","it","i","have","one","them",
                      "some","can","you","me","tell","what","does","how","that","this","open","cool","please",
                      "my","look","and","with","the","про","что","мне","это","там","есть","моих","для","как"}
            terms = [t for t in terms if len(t)>1 and t not in filler]
        if not terms:
            return []
        with self.changed:
            hits = []
            for ident, row in self.rows.items():
                url, name, body = row["source"]
                title, text, location = name.casefold(), body.casefold(), url.casefold()
                scores = [6 if t in title else 2 if t in text else 1 if t in location else 0 for t in terms]
                lexical = all(scores)
                similarity = float(row["vector"] @ vector) if vector is not None and row["vector"] is not None else 0
                if not lexical and similarity < .50 and not (asking and any(scores)):
                    continue
                first = min((text.find(t) for t in terms if t in text), default=0)
                offset = max(0, first-65)
                preview = " ".join(body[offset:offset+210].split())
                hits.append(((lexical, sum(scores) if lexical or asking else 0, similarity, name.casefold()), {
                    "id":ident, "kind":"tab", "name":name, "path":url, "preview":preview or url}))
            hits.sort(key=lambda item:(-item[0][0],-item[0][1],-item[0][2],item[0][3]))
            return [row for _,row in hits[:limit]]

    def list_open(self, limit):
        with self.changed:
            return [{"id": ident, "kind": "tab", "name": name, "path": url, "preview": url}
                    for ident, row in list(self.rows.items())[:limit]
                    for url, name, _ in [row["source"]]]

    def question(self, query, engine):
        with self.changed:
            encoded = any(row["vector"] is not None for row in self.rows.values())
        vector = engine.query_vector(query)[0] if encoded and not engine.paused.is_set() else None
        matches = self.search(query, 1, vector, asking=True)
        if not matches:
            raise ValueError("No matching open tab. Check this site’s Selflayer extension access.")
        return [self.attachment(row["id"]) for row in matches]

    def attachment(self, ident):
        with self.changed:
            row = self.rows.get(ident)
            if row is None:
                raise ValueError("That tab changed or closed. Search again.")
            url, name, body = row["source"]
            text = clipped(url + "\n" + body, 3000)
            return dict(id=ident, name=name, text=text, excerpt=True)

    def focus(self, ident):
        with self.changed:
            row = self.rows.get(ident)
            if row is None:
                raise ValueError("That tab changed or closed.")
            browser, tab = row["browser"], row["tab"]
            ticket, ready, answer = secrets.token_hex(12), threading.Event(), []
            browser.pending[ticket] = (tab, ready, answer)
        try:
            browser.send(dict(op="focus", tab=tab, url=row["source"][0], request=ticket))
            ready.wait(2)
            with self.changed:
                if self.rows.get(ident) is not row:
                    raise ValueError("That tab changed or closed. Search again.")
                if not answer or not answer[0]:
                    raise ValueError("The browser could not focus that tab.")
        finally:
            with self.changed:
                browser.pending.pop(ticket, None)
