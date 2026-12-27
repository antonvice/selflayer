"""Private desktop OAuth and a fixed-origin Gmail client for Selflayer."""
import base64
import contextlib
import hashlib
from http.server import BaseHTTPRequestHandler, HTTPServer
import json
import os
from pathlib import Path
import secrets
import subprocess
import time
from urllib.error import HTTPError
from urllib.parse import parse_qs, urlencode, urlsplit
from urllib.request import build_opener, ProxyHandler, Request

from setup_studio import NoRedirect, write_private

SCOPE = "https://www.googleapis.com/auth/gmail.modify"
TOKEN_URL = "https://oauth2.googleapis.com/token"
ROOT = "https://gmail.googleapis.com/gmail/v1/users/me"
HTTP = build_opener(ProxyHandler({}), NoRedirect())


class GmailError(RuntimeError):
    def __init__(self, code, status):
        super().__init__(status)
        self.code = code


def request(url, body=None, token=None, form=False):
    data = None
    headers = {"Accept": "application/json"}
    if body is not None:
        data = (urlencode(body) if form else json.dumps(body)).encode()
        headers["Content-Type"] = "application/x-www-form-urlencoded" if form else "application/json"
    if token:
        headers["Authorization"] = "Bearer " + token
    try:
        with HTTP.open(Request(url, data=data, headers=headers), timeout=20) as response:
            payload = response.read(12 * 1024 * 1024 + 1)
    except HTTPError as error:
        if url == TOKEN_URL and error.code in (400, 401):
            raise GmailError(401, "Reconnect Gmail") from None
        raise GmailError(error.code, f"Gmail returned HTTP {error.code}") from None
    if len(payload) > 12 * 1024 * 1024:
        raise GmailError(413, "Gmail response too large")
    return json.loads(payload)


def desktop_client(root):
    path = root / "google-client.json"
    if not path.exists():
        path = Path.home() / ".hermes/google_client_secret.json"
    try:
        data = json.loads(path.read_bytes())["installed"]
        return {k: data[k] for k in ("client_id", "client_secret")}
    except (OSError, ValueError, KeyError, TypeError):
        raise GmailError(401, "Add a Google Desktop OAuth client to the triage folder") from None


class Gmail:
    def __init__(self, root):
        self.root = root
        self.path = root / "google-token.json"
        self.access = None
        self.expires = 0

    def publish_token(self, token):
        self.root.mkdir(parents=True, exist_ok=True, mode=0o700)
        write_private(self.path, json.dumps(token))

    def access_token(self):
        if self.access and time.monotonic() < self.expires:
            return self.access
        try:
            token = json.loads(self.path.read_bytes())
            if SCOPE not in token["scope"].split():
                raise ValueError()
            refresh = token["refresh_token"]
        except (OSError, ValueError, KeyError, TypeError):
            raise GmailError(401, "Connect Gmail") from None
        response = request(TOKEN_URL, {
            **desktop_client(self.root), "grant_type": "refresh_token", "refresh_token": refresh,
        }, form=True)
        self.access = response["access_token"]
        self.expires = time.monotonic() + max(0, int(response.get("expires_in", 3600)) - 60)
        return self.access

    def api(self, path, params=None, body=None):
        url = ROOT + path + (("?" + urlencode(params, doseq=True)) if params else "")
        return request(url, body, self.access_token())


def connect(root):
    client = desktop_client(root)
    state, verifier = secrets.token_urlsafe(32), secrets.token_urlsafe(64)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip("=")
    result = {}

    class Callback(BaseHTTPRequestHandler):
        def setup(self):
            self.request.settimeout(3)
            super().setup()

        def log_message(self, *_):
            pass

        def do_GET(self):
            url = urlsplit(self.path)
            params = parse_qs(url.query)
            valid = url.path == "/oauth" and secrets.compare_digest(params.get("state", [""])[0], state)
            if valid:
                result["code"] = params.get("code", [None])[0]
            self.send_response(200 if valid else 400)
            self.send_header("Content-Type", "text/plain; charset=utf-8")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Referrer-Policy", "no-referrer")
            self.end_headers()
            self.wfile.write(b"Return to Selflayer Workflows." if valid else b"Invalid authorization callback.")

    with HTTPServer(("127.0.0.1", 0), Callback) as server:
        server.timeout = 1
        redirect = f"http://127.0.0.1:{server.server_port}/oauth"
        url = "https://accounts.google.com/o/oauth2/v2/auth?" + urlencode({
            "client_id": client["client_id"], "redirect_uri": redirect, "response_type": "code",
            "scope": SCOPE, "access_type": "offline", "prompt": "consent", "state": state,
            "code_challenge": challenge, "code_challenge_method": "S256",
        })
        subprocess.run(["/usr/bin/open", url], check=True, timeout=8)
        deadline = time.monotonic() + 150
        while "code" not in result and time.monotonic() < deadline:
            with contextlib.suppress(BrokenPipeError, ConnectionResetError):
                server.handle_request()
    if not result.get("code"):
        raise GmailError(401, "Gmail connection cancelled or timed out")
    token = request(TOKEN_URL, {**client, "code": result["code"], "code_verifier": verifier,
                               "redirect_uri": redirect, "grant_type": "authorization_code"}, form=True)
    if SCOPE not in token.get("scope", "").split() or not token.get("refresh_token"):
        raise GmailError(401, "Approve Gmail management access to connect triage")
    profile = request(ROOT + "/profile", token=token["access_token"])
    return {"refresh_token": token["refresh_token"], "scope": token["scope"]}, profile
