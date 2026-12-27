"""Local health snapshot for Settings. Only an explicit Test can contact Gmail or open folders."""
import hashlib
import json
import os
from pathlib import Path
import sqlite3
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
from gmail_connector import Gmail, GmailError, SCOPE
import hermes_memory

SUPPORT = Path.home() / "Library/Application Support"
SEARCH = SUPPORT / "Whisperpunk/Search/files.sqlite3"
GMAIL = SUPPORT / "com.antonvice.murmur/GmailTriage"


def row(query):
    try:
        db = sqlite3.connect(SEARCH.as_uri() + "?mode=ro", uri=True, timeout=0.3)
        try:
            return db.execute(query).fetchone()
        finally:
            db.close()
    except sqlite3.Error:
        return None


def gmail_status(test=False):
    state = row("SELECT account, status FROM triage_settings WHERE id=1")
    client = Gmail(GMAIL)
    if not state:
        return "unknown"
    if not state[0] or not client.path.is_file():
        return "unconfigured"
    try:
        token = json.loads(client.path.read_bytes())
        if not token.get("refresh_token") or SCOPE not in token["scope"].split():
            return "denied"
        if not test:
            return "denied" if "reconnect" in state[1].lower() else "configured"
        mailbox = client.api("/profile")["emailAddress"]
        return "ready" if hashlib.sha256(mailbox.lower().encode()).hexdigest() == state[0] else "denied"
    except GmailError as e:
        return "denied" if e.code in (400, 401, 403) else "unknown"
    except (OSError, ValueError, AttributeError, KeyError, TypeError):
        return "unknown"


def browser_host():
    path = SUPPORT / "Google/Chrome/NativeMessagingHosts/com.antonvice.whisperpunk.tabs.json"
    try:
        host = json.loads(path.read_bytes())
        return "registered" if os.access(host["path"], os.X_OK) else "denied"
    except FileNotFoundError:
        return "unconfigured"
    except (OSError, ValueError, KeyError, TypeError):
        return "unknown"


def snapshot():
    result = dict(gmail=gmail_status(), tabs=browser_host())
    shop = row("SELECT enabled,status FROM shop_sync WHERE id=1")
    if shop:
        result["shop"] = ("denied" if shop[1] == "Reconnect Shop" else "off" if not shop[0]
                          else "synced" if shop[1] == "Up to date" else "unknown")
    clip = row("SELECT days FROM bar_clipboard_settings WHERE id=1")
    if clip:
        result["clipboard"] = "enabled" if clip[0] else "off"
    triage = row("SELECT enabled,mode,status FROM triage_settings WHERE id=1")
    if triage:
        result["triage"] = ("off" if not triage[0] else "preview" if triage[1] == "preview"
                            else "blocked" if result["gmail"] in ("denied", "unconfigured")
                            else "retry" if "retry" in triage[2].lower() else "enabled")
    try:
        state = hermes_memory.status()
        result.update(hermes="running" if state["gateway"] == "running" else "offline",
                      telegram="unconfigured" if not state["configured"] else
                      "connected" if state["telegram"] == "connected" else "offline",
                      bridge="enabled" if state["connected"] else "off",
                      agenda="enabled" if state["calendar"] and state["connected"] else "off")
    except (ValueError, OSError, TypeError, AttributeError):
        pass
    return result


def folders():
    for name in ("Desktop", "Documents", "Downloads", "Library/Mobile Documents/com~apple~CloudDocs"):
        try:
            with os.scandir(Path.home() / name):
                pass
        except FileNotFoundError:
            continue
        except OSError:
            return "denied"
    return "ready"


if __name__ == "__main__":
    if sys.argv[1:] == ["folders"]:
        print(json.dumps({"files": folders()}))
    elif sys.argv[1:] == ["gmail"]:
        print(json.dumps({"gmail": gmail_status(True)}))
    else:
        print(json.dumps(snapshot()))
