"""Selflayer memory transport. Run with --help for the owner CLI."""

import argparse
import fcntl
import hmac
import json
import os
import re
import secrets
import socket
from urllib.parse import urlencode
import socketserver
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from brain_store import Store, WRITES, durable, encode

ROOT = Path(
    os.environ.get(
        "SELFLAYER_BRAIN_HOME",
        Path.home() / "Library/Application Support/Selflayer/Brain",
    )
)
READS = {"recent", "get", "recall", "neighborhood"}
MAX = 256 * 1024


def prepare():
    ROOT.mkdir(parents=True, exist_ok=True, mode=0o700)
    if ROOT.stat().st_uid != os.getuid() or ROOT.stat().st_mode & 0o077:
        raise ValueError("Memory directory must be private to its owner")
    (ROOT / "grants").mkdir(mode=0o700, exist_ok=True)


def name(value):
    if not isinstance(value, str) or not re.fullmatch(r"[a-zA-Z0-9_-]{1,64}", value):
        raise ValueError("Use a simple project or client name")
    return value


def grant(client, scope, write=False):
    prepare()
    p = ROOT / "grants" / (name(client) + ".json")
    with (ROOT / "grant.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        if p.exists():
            old = json.loads(p.read_text())
            if old["scope"] != scope or old["write"] != write:
                raise ValueError(
                    "Choose a different grant name for different permissions"
                )
        else:
            durable(
                p,
                encode(
                    dict(
                        scope=name(scope), write=write, token=secrets.token_urlsafe(32)
                    )
                ),
            )
    return p


def request(client, op, args):
    deadline = time.monotonic() + 10
    while True:
        value = _once(client, op, args)
        if (
            op != "recall"
            or args.get("wait") is False
            or not value["semantic_pending"]
            or time.monotonic() >= deadline
        ):
            return value
        time.sleep(0.12)


def _once(client, op, args):
    prepare()
    cfg = json.loads((ROOT / "grants" / (name(client) + ".json")).read_text())
    path = str(ROOT / "brain.sock")
    with socket.socket(socket.AF_UNIX) as sock:
        sock.settimeout(15)
        try:
            sock.connect(path)
        except (ConnectionRefusedError, FileNotFoundError):
            runtime = (
                Path.home()
                / "Library/Application Support/Whisperpunk/Search/venv/bin/python"
            )
            subprocess.Popen(
                [
                    str(runtime) if runtime.is_file() else sys.executable,
                    "-B",
                    str(Path(__file__).resolve()),
                    "serve",
                ],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                start_new_session=True,
            )
            for _ in range(150):
                time.sleep(0.04)
                try:
                    sock.connect(path)
                    break
                except (ConnectionRefusedError, FileNotFoundError):
                    continue
            else:
                raise ValueError("Local memory service could not start")
        sock.sendall(
            (
                encode(dict(client=client, token=cfg["token"], op=op, args=args)) + "\n"
            ).encode()
        )
        raw = sock.makefile("rb").readline(4 * 1024 * 1024)
        if not raw:
            raise ValueError("Local memory service disconnected")
        reply = json.loads(raw)
    if "error" in reply:
        raise ValueError(reply["error"])
    return reply["result"]


class Service:
    def __init__(self):
        self.store = Store(ROOT)
        if os.environ.get("SELFLAYER_BRAIN_LEXICAL_ONLY") != "1":
            from brain_semantic import SemanticIndex

            self.store.semantic = SemanticIndex(ROOT, self.store.db)
        self.lock = threading.Lock()
        self.sessions = {}
        self.http = None

    def call(self, packet):
        client = name(packet["client"])
        cfg = json.loads((ROOT / "grants" / (client + ".json")).read_text())
        if not hmac.compare_digest(cfg["token"], packet["token"]):
            raise ValueError("Invalid memory grant")
        scope, op, args = cfg["scope"], packet["op"], packet["args"]
        if "scope" in args and args["scope"] != scope:
            raise ValueError("Outside granted scope")
        with self.lock:
            self.last_use = time.monotonic()
            if op == "viewer":
                if not self.http:
                    self.http = ThreadingHTTPServer(("127.0.0.1", 0), Viewer)
                    self.http.service = self
                    threading.Thread(
                        target=self.http.serve_forever, daemon=True
                    ).start()
                token = secrets.token_urlsafe(32)
                self.sessions = {
                    k: v for k, v in self.sessions.items() if v[1] > time.monotonic()
                }
                self.sessions[token] = (scope, time.monotonic() + 1800)
                params = {"session": token}
                if args.get("id"):
                    self.store.row(scope, args["id"])
                    params["id"] = args["id"]
                return {
                    "url": f"http://127.0.0.1:{self.http.server_port}/#"
                    + urlencode(params)
                }
            if op in READS:
                return self.store.read(scope, op, args)
            if op in WRITES and cfg["write"]:
                if getattr(self.store, "broken", False):
                    raise ValueError("Memory projection needs replay; restart service")
                return self.store.write(scope, client, op, args)
            raise ValueError("Operation outside memory grant")


class Viewer(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def valid_host(self):
        host = "127.0.0.1:" + str(self.server.server_port)
        return (
            self.headers.get("Host") == host
            and self.headers.get("Origin", "http://" + host) == "http://" + host
        )

    def send_data(self, data, mime):
        self.send_response(200)
        self.send_header("Content-Type", mime)
        self.send_header("Cache-Control", "no-store")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header(
            "Content-Security-Policy",
            "default-src 'self'; object-src 'none'; frame-ancestors 'none'; base-uri 'none'",
        )
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        assets = {
            "/": ("brain.html", "text/html; charset=utf-8"),
            "/brain.js": ("brain.js", "text/javascript"),
            "/brain.css": ("brain.css", "text/css"),
        }
        if not self.valid_host() or self.path not in assets:
            return self.send_error(404)
        filename, mime = assets[self.path]
        self.send_data(Path(__file__).with_name(filename).read_bytes(), mime)

    def do_POST(self):
        op = self.path.removeprefix("/api/")
        svc = self.server.service
        if op not in READS or not self.valid_host():
            return self.send_error(403)
        try:
            self.connection.settimeout(5)
            length = int(self.headers["Content-Length"])
            if not 0 < length <= MAX:
                return self.send_error(413)
            args = json.loads(self.rfile.read(length))
            with svc.lock:
                scope, expires = svc.sessions[
                    self.headers["Authorization"].removeprefix("Bearer ")
                ]
                if expires <= time.monotonic():
                    return self.send_error(403)
                result = svc.store.read(scope, op, args)
        except (KeyError, AttributeError):
            return self.send_error(403)
        except (ValueError, TypeError):
            return self.send_error(400)
        self.send_data(encode(result).encode(), "application/json")


class Handler(socketserver.StreamRequestHandler):
    def handle(self):
        try:
            self.connection.settimeout(15)
            raw = self.rfile.readline(MAX + 1)
            if len(raw) > MAX:
                raise ValueError("Request too large")
            reply = {"result": self.server.service.call(json.loads(raw))}
        except (KeyError, FileNotFoundError, TypeError):
            reply = {"error": "Invalid request or grant"}
        except ValueError as exc:
            reply = {"error": str(exc)}
        except Exception:
            reply = {"error": "Memory storage unavailable"}
        self.wfile.write((encode(reply) + "\n").encode())


def serve():
    prepare()
    with (ROOT / "daemon.lock").open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return
        path = ROOT / "brain.sock"
        path.unlink(missing_ok=True)
        service = Service()
        with socketserver.UnixStreamServer(str(path), Handler) as server:
            path.chmod(0o600)
            server.service = service
            server.timeout = 15
            service.last_use = time.monotonic()
            while not getattr(service.store, "broken", False):
                server.handle_request()
                with service.lock:
                    if time.monotonic() - service.last_use > 120 and not any(
                        expiry > time.monotonic()
                        for _, expiry in service.sessions.values()
                    ):
                        break
            path.unlink(missing_ok=True)
            service.store.db.close()


def launcher(action, data):
    if action == "brain_recall" and not (ROOT / "vault").is_dir():
        return {"results": [], "semantic": "empty", "semantic_pending": False}
    grant("selflayer-personal", "personal", True)
    if action == "brain_graph":
        # Token stays in the URL fragment, outside HTTP requests and server logs.
        url = request(
            "selflayer-personal",
            "viewer",
            {"id": data.get("item") if data.get("item") != "graph" else None},
        )["url"]
        subprocess.run(["/usr/bin/open", url], check=True)
        return {"opened": True}
    if action == "brain_remember":
        return request(
            "selflayer-personal",
            "remember",
            dict(
                text=data["value"],
                source="Selflayer " + data.get("surface", "Punk Bar"),
                key=data.get("key") or secrets.token_hex(16),
            ),
        )
    return request(
        "selflayer-personal",
        "recall",
        {"query": data["query"], "wait": False, "limit": data.get("limit", 10)},
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("serve")
    g = sub.add_parser("grant")
    g.add_argument("client")
    g.add_argument("scope")
    g.add_argument("--write", action="store_true")
    c = sub.add_parser("call")
    c.add_argument("client")
    c.add_argument("operation", choices=sorted(READS | WRITES | {"viewer"}))
    c.add_argument("args", nargs="?", default="{}")
    a = parser.parse_args()
    if a.command == "serve":
        serve()
    elif a.command == "grant":
        grant(a.client, a.scope, a.write)
        print("Grant ready")
    else:
        print(
            json.dumps(
                request(a.client, a.operation, json.loads(a.args)),
                ensure_ascii=False,
                indent=2,
            )
        )
