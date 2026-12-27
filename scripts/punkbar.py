"""Punk Bar's local catalog, typed tools, and private text clipboard history."""
from contextlib import closing
from datetime import datetime
from decimal import Decimal
import json
from pathlib import Path
import re
import select
import sqlite3
import subprocess
import time
import unicodedata
from urllib.parse import quote, urlsplit

TOOLS = {row["id"]: row for row in json.loads(Path(__file__).with_name("punkbar-tools.json").read_text())}
PINNABLE = frozenset(("app", "contact", "file", "text", "document", "image", "audio", "video",
                      "folder", "archive", "widget", "workflow", "quicklink", "snippet", "note", "chat"))
RETENTIONS = (0, 1, 7, 30)
UNITS = {}


def units(group, scale, *names, offset="0"):
    entry = group, Decimal(scale), Decimal(offset), names[0]
    UNITS.update((name, entry) for name in names)


units("length", "1", "m", "meter", "meters", "metre", "metres")
units("length", "1000", "km", "kilometer", "kilometers", "kilometre", "kilometres")
units("length", ".01", "cm", "centimeter", "centimeters")
units("length", ".001", "mm", "millimeter", "millimeters")
units("length", "1609.344", "mi", "mile", "miles")
units("length", ".3048", "ft", "foot", "feet")
units("length", ".0254", "in", "inch", "inches")
units("length", ".9144", "yd", "yard", "yards")
units("mass", "1", "kg", "kilogram", "kilograms")
units("mass", ".001", "g", "gram", "grams")
units("mass", ".45359237", "lb", "lbs", "pound", "pounds")
units("mass", ".028349523125", "oz", "ounce", "ounces")
units("volume", "1", "L", "l", "liter", "liters", "litre", "litres")
units("volume", ".001", "mL", "ml", "milliliter", "milliliters")
units("volume", "3.785411784", "gal", "gallon", "gallons", "us gal")
units("volume", ".2365882365", "cup", "cups", "us cup")
units("time", "1", "s", "sec", "seconds", "second")
units("time", "60", "min", "minute", "minutes")
units("time", "3600", "h", "hour", "hours", "hrs")
units("time", "86400", "d", "day", "days")
units("data", "1", "B", "b", "byte", "bytes")
units("data", "1000", "kB", "kb")
units("data", "1000000", "MB", "mb")
units("data", "1000000000", "GB", "gb")
units("data", "1024", "KiB", "kib")
units("data", "1048576", "MiB", "mib")
units("data", "1073741824", "GiB", "gib")
units("temperature", "1", "°C", "c", "°c", "celsius")
units("temperature", str(Decimal(5) / 9), "°F", "f", "°f", "fahrenheit", offset="-32")
units("temperature", "1", "K", "k", "kelvin", offset="-273.15")


def convert(text):
    match = re.fullmatch(r"([+-]?\d{1,16}(?:\.\d{1,10})?)\s*([a-z° ]+?)\s+(?:to|in)\s+([a-z° ]+)", text.strip(), re.I)
    if not match:
        raise ValueError("Use a conversion like 5 km to miles.")
    value, start, end = match.groups()
    left = UNITS.get(start.strip().lower())
    right = UNITS.get(end.strip().lower())
    if not left or not right or left[0] != right[0]:
        raise ValueError("Choose compatible, supported units.")
    result = (Decimal(value) + left[2]) * left[1] / right[1] - right[2]
    text = format(Decimal(format(result, ".11g")).normalize(), "f")
    return ("0" if result == 0 else text) + " " + right[3]


def install(db):
    db.execute("""CREATE TABLE IF NOT EXISTS bar_saved(
        key TEXT PRIMARY KEY, row TEXT NOT NULL, pinned INTEGER NOT NULL DEFAULT 0,
        alias TEXT NOT NULL DEFAULT '', count INTEGER NOT NULL DEFAULT 0, used REAL NOT NULL DEFAULT 0)""")
    db.execute("""CREATE UNIQUE INDEX IF NOT EXISTS bar_alias ON bar_saved(alias) WHERE alias!=''""")
    db.execute("""CREATE TABLE IF NOT EXISTS bar_items(
        id INTEGER PRIMARY KEY AUTOINCREMENT, kind TEXT NOT NULL CHECK(kind IN ('quicklink','snippet')),
        name TEXT NOT NULL, content TEXT NOT NULL)""")
    db.execute("""CREATE UNIQUE INDEX IF NOT EXISTS bar_item_name ON bar_items(kind,lower(name))""")
    db.execute("""CREATE TABLE IF NOT EXISTS bar_notes(
        id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL, content TEXT NOT NULL)""")
    db.execute("CREATE UNIQUE INDEX IF NOT EXISTS bar_note_name ON bar_notes(lower(name))")
    db.execute("""CREATE TABLE IF NOT EXISTS bar_calculations(
        id INTEGER PRIMARY KEY AUTOINCREMENT, expression TEXT NOT NULL UNIQUE,
        result TEXT NOT NULL, used REAL NOT NULL)""")
    db.execute("""CREATE TABLE IF NOT EXISTS bar_clipboard(
        id INTEGER PRIMARY KEY AUTOINCREMENT, text TEXT NOT NULL UNIQUE, stamp REAL NOT NULL)""")
    db.execute("""CREATE TABLE IF NOT EXISTS bar_clipboard_settings(
        id INTEGER PRIMARY KEY CHECK(id=1), days INTEGER NOT NULL, updated REAL NOT NULL)""")
    db.execute("INSERT OR IGNORE INTO bar_clipboard_settings VALUES(1,0,0)")


def text_arg(value, limit=200):
    if not isinstance(value, str) or not value.strip() or len(value) > limit or "\0" in value:
        raise ValueError("Enter a valid value.")
    return value.strip()


def validate_tool(tool):
    if not isinstance(tool, dict) or set(tool) != {"id", "args"} or not isinstance(tool["id"], str):
        raise ValueError("Invalid command node.")
    spec = TOOLS.get(tool["id"])
    args = tool["args"]
    if not spec or not isinstance(args, dict) or set(args) != {spec["argument"]}:
        raise ValueError("Choose a command and supply its declared input.")
    value = text_arg(args[spec["argument"]], 260)
    if spec["id"] == "convert":
        convert(value)
    return spec["id"], value


def execute(db, tool):
    ident, value = validate_tool(tool)
    if ident == "convert":
        return {"text": convert(value), "count": 1}
    if ident == "find_files":
        names = [r[0] for r in db.execute(
            "SELECT name FROM files WHERE instr(lower(name),lower(?))>0 ORDER BY id DESC LIMIT 3", (value,))]
        return {"text": ", ".join(names) or "No matching files", "count": len(names)}
    if ident == "snippet":
        hit = db.execute("SELECT content FROM bar_items WHERE kind='snippet' AND lower(name)=lower(?)", (value,)).fetchone()
        return {"text": render_snippet(hit[0]) if hit else "No matching snippet", "count": int(hit is not None)}
    if ident != "notify":
        raise ValueError("Command unavailable.")
    notice = db.execute("INSERT INTO index_notices(kind,count,detail) VALUES('workflow',0,?)", (value,)).lastrowid
    return {"text": value, "count": 0, "notice": notice}


def target_key(row):
    return f"{row['kind']}:{row['id']}"


def saved_target(row):
    if not isinstance(row, dict) or row.get("kind") not in PINNABLE:
        raise ValueError("This result cannot be saved.")
    ident = row.get("id")
    if type(ident) is not int and (not isinstance(ident, str) or not ident or len(ident) > 260):
        raise ValueError("Invalid result.")
    return {"id": ident, "kind": row["kind"], "name": text_arg(row.get("name"), 400),
            "path": str(row.get("path", ""))[:4096], "preview": str(row.get("preview", ""))[:240]}


def quicklink(value):
    value = text_arg(value, 3000)
    if any(ord(c) < 32 or ord(c) == 127 for c in value):
        raise ValueError("Enter a single-line URL or path.")
    is_template = "{query}" in value
    if value.startswith(("/", "~/")) and not is_template:
        return str(Path(value).expanduser())
    url = urlsplit(value)
    if (url.scheme not in ("https", "http") or not url.hostname or "@" in url.netloc
            or "{query}" in url.netloc or "\\" in value or any(c.isspace() for c in value)):
        raise ValueError("Enter a web URL or absolute path. Use {query} in a URL’s path or query.")
    return value


def quicklink_target(value, query):
    value = quicklink(value)
    if "{query}" not in value:
        return value
    return value.replace("{query}", quote(text_arg(query, 300), safe=""))


def render_snippet(content, now=None):
    local = now or datetime.now()
    values = {"date": local.strftime("%Y-%m-%d"), "time": local.strftime("%H:%M"),
              "datetime": local.strftime("%Y-%m-%d %H:%M")}
    return re.sub(r"\{\{(date|time|datetime)\}\}", lambda match: values[match[1]], content)


def library_row(ident, kind, name, content):
    row = {"id": ident, "kind": kind, "name": name,
           "path": {"quicklink": "Quicklinks", "snippet": "Snippets", "note": "Notes"}[kind]}
    if kind == "quicklink":
        return {**row, "preview": content, "parameterized": "{query}" in content}
    preview = " ".join(content.split())[:120] if kind == "note" else "Copy snippet"
    return {**row, "preview": preview}


def trim_clipboard(db, days, now):
    if not days:
        db.execute("DELETE FROM bar_clipboard")
        return
    db.execute("DELETE FROM bar_clipboard WHERE stamp<?", (now - days * 86400,))
    db.execute("DELETE FROM bar_clipboard WHERE id IN (SELECT id FROM bar_clipboard ORDER BY stamp DESC,id DESC LIMIT -1 OFFSET 250)")


def capture(db, value, now, generation=None):
    if not isinstance(value, str) or not value.strip() or len(value.encode()) > 16384 or "\0" in value:
        return
    days, updated = db.execute("SELECT days,updated FROM bar_clipboard_settings").fetchone()
    if days and (generation is None or updated == generation):
        db.execute("INSERT INTO bar_clipboard(text,stamp) VALUES(?,?) ON CONFLICT(text) DO UPDATE SET stamp=excluded.stamp", (value, now))
        trim_clipboard(db, days, now)


def command(catalog, request):
    action = request["action"]
    if action in ("brain_remember","brain_recall","brain_graph"):
        from brain import launcher
        return launcher(action,request)
    now = time.time()
    with closing(catalog.connect()) as db, db:
        if action == "tools":
            return list(TOOLS.values())
        if action == "state":
            saved = {}
            for key, row, pinned, alias, count, used in db.execute(
                "SELECT key,row,pinned,alias,count,used FROM bar_saved ORDER BY (pinned OR alias!='') DESC, used DESC"):
                saved[key] = {"row": json.loads(row), "pinned": bool(pinned), "alias": alias,
                              "rank": min(count, 30) / (1 + max(0, now - used) / 604800), "used": used if count else 0}
            items = [library_row(ident, kind, name, content) for ident, kind, name, content in db.execute(
                "SELECT id,kind,name,content FROM bar_items ORDER BY name")]
            items.extend(library_row(ident, "note", name, content) for ident, name, content in db.execute(
                "SELECT id,name,substr(content,1,180) FROM bar_notes ORDER BY name"))
            return {"saved": saved, "items": items, "tools": list(TOOLS.values())}
        if action in ("pin", "alias", "chosen"):
            row = saved_target(request["row"])
            key = target_key(row)
            db.execute("INSERT INTO bar_saved(key,row) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET row=excluded.row",
                       (key, json.dumps(row, ensure_ascii=False)))
            if action == "pin":
                db.execute("UPDATE bar_saved SET pinned=? WHERE key=?", (bool(request.get("value")), key))
            elif action == "alias":
                value = unicodedata.normalize("NFKD", str(request.get("value", "")).strip().lower())
                value = "".join(c for c in value if not unicodedata.category(c).startswith("M"))
                if value and not re.fullmatch(r"[\w.-]{1,28}", value):
                    raise ValueError("Use a short alias without spaces.")
                try:
                    db.execute("UPDATE bar_saved SET alias=? WHERE key=?", (value, key))
                except sqlite3.IntegrityError:
                    raise ValueError("That alias already exists.") from None
            else:
                db.execute("UPDATE bar_saved SET count=min(count+1,1000),used=? WHERE key=?", (now, key))
                db.execute("DELETE FROM bar_saved WHERE key IN (SELECT key FROM bar_saved WHERE pinned=0 AND alias='' ORDER BY used DESC LIMIT -1 OFFSET 768)")
            return True
        if action == "calculations":
            q = str(request.get("query", ""))[:200].casefold()
            return [{"id":ident,"kind":"calculation-history","name":answer,"path":expr,"preview":expr}
                    for ident, expr, answer in db.execute(
                        "SELECT id,expression,result FROM bar_calculations ORDER BY used DESC,id DESC")
                    if q in expr.casefold() or q in answer.casefold()]
        if action == "calculation_save":
            expr = text_arg(request.get("expression"), 260)
            answer = text_arg(request.get("result"), 100)
            db.execute("""INSERT INTO bar_calculations(expression,result,used) VALUES(?,?,?)
                          ON CONFLICT(expression) DO UPDATE SET result=excluded.result,used=excluded.used""",
                       (expr, answer, now))
            db.execute("""DELETE FROM bar_calculations WHERE id IN
                          (SELECT id FROM bar_calculations ORDER BY used DESC,id DESC LIMIT -1 OFFSET 100)""")
            return True
        if action == "calculation_remove":
            db.execute("DELETE FROM bar_calculations WHERE id=?", (request["item"],))
            return True
        if action == "notes_search":
            q = str(request.get("query", ""))[:250].casefold().split()
            rows = db.execute("SELECT id,name,content FROM bar_notes ORDER BY id DESC")
            return [library_row(ident, "note", title, content) for ident, title, content in rows
                    if all(word in (title + "\n" + content).casefold() for word in q)]
        if action == "save_note":
            name, content = text_arg(request.get("name"), 80), request.get("value")
            if not isinstance(content, str) or len(content) > 5000 or "\0" in content:
                raise ValueError("Notes can contain up to 5,000 characters.")
            item = request.get("item")
            try:
                if item is None:
                    db.execute("BEGIN IMMEDIATE")
                    if db.execute("SELECT count(*) FROM bar_notes").fetchone()[0] >= 200:
                        raise ValueError("Notes library is full.")
                    item = db.execute("INSERT INTO bar_notes(name,content) VALUES(?,?)", (name, content)).lastrowid
                elif not db.execute("UPDATE bar_notes SET name=?,content=? WHERE id=?", (name, content, item)).rowcount:
                    raise ValueError("This note no longer exists.")
                row = library_row(item, "note", name, content)
                db.execute("UPDATE bar_saved SET row=? WHERE key=?", (json.dumps(row, ensure_ascii=False), target_key(row)))
            except sqlite3.IntegrityError:
                raise ValueError("A note with that name already exists.") from None
            return row
        if action in ("get_note", "delete_note"):
            item = db.execute("SELECT id,name,content FROM bar_notes WHERE id=?", (request["item"],)).fetchone()
            if item is None:
                raise ValueError("This note no longer exists.")
            if action == "delete_note":
                db.execute("DELETE FROM bar_notes WHERE id=?", (request["item"],))
                db.execute("DELETE FROM bar_saved WHERE key=?", (f"note:{request['item']}",))
            return dict(item)
        if action == "save_item":
            kind = request.get("kind")
            name = text_arg(request.get("name"), 80)
            if kind not in ("quicklink", "snippet"):
                raise ValueError("Choose a quicklink or snippet.")
            content = request.get("value")
            if kind == "quicklink":
                content = quicklink(content)
            else:
                text_arg(content, 5000)
            if request.get("item") is None and db.execute("SELECT count(*) FROM bar_items").fetchone()[0] >= 200:
                raise ValueError("Shortcut library is full.")
            try:
                if request.get("item") is None:
                    db.execute("INSERT INTO bar_items(kind,name,content) VALUES(?,?,?)", (kind, name, content))
                else:
                    if not db.execute("UPDATE bar_items SET name=?,content=? WHERE id=? AND kind=?",
                                      (name, content, request["item"], kind)).rowcount:
                        raise ValueError("This item no longer exists.")
                    row = library_row(request["item"], kind, name, content)
                    db.execute("UPDATE bar_saved SET row=? WHERE key=?", (json.dumps(row, ensure_ascii=False), target_key(row)))
            except sqlite3.IntegrityError:
                raise ValueError("An item with that name already exists.") from None
            return True
        if action in ("get_item", "delete_item", "quicklink_target", "snippet_text"):
            row = db.execute("SELECT id,kind,name,content FROM bar_items WHERE id=?", (request["item"],)).fetchone()
            if row is None:
                raise ValueError("This item no longer exists.")
            item = dict(row)
            if action == "quicklink_target" and item["kind"] == "quicklink":
                return quicklink_target(item["content"], request.get("query"))
            if action == "snippet_text" and item["kind"] == "snippet":
                return render_snippet(item["content"])
            if action in ("quicklink_target", "snippet_text"):
                raise ValueError("Wrong shortcut type.")
            if action == "delete_item":
                db.execute("DELETE FROM bar_items WHERE id=?", (item["id"],))
                db.execute("DELETE FROM bar_saved WHERE key=?", (target_key(item),))
            return item
        if action.startswith("clipboard"):
            db.execute("PRAGMA secure_delete=ON")
        if action == "clipboard":
            days = db.execute("SELECT days FROM bar_clipboard_settings").fetchone()[0]
            trim_clipboard(db, days, now)
            q = str(request.get("query", ""))[:200]
            rows = [{"id":ident,"kind":"clipboard","name":" ".join(text.split())[:100],
                     "path":"Clipboard history","preview":time.strftime("%b %d %H:%M", time.localtime(stamp))}
                    for ident,text,stamp in db.execute(
                        "SELECT id,text,stamp FROM bar_clipboard WHERE instr(lower(text),lower(?))>0 OR ?='' ORDER BY stamp DESC LIMIT 50",(q,q))]
            return {"days": days, "rows": rows}
        if action in ("clipboard_retention","clipboard_clear","clipboard_remove"):
            if action == "clipboard_retention":
                days = request.get("days")
                if type(days) is not int or days not in RETENTIONS:
                    raise ValueError("Choose 1, 7 or 30 days, or Off.")
                db.execute("UPDATE bar_clipboard_settings SET days=?,updated=?", (days, now))
                trim_clipboard(db, days, now)
            elif action == "clipboard_clear":
                db.execute("DELETE FROM bar_clipboard")
            else:
                db.execute("DELETE FROM bar_clipboard WHERE id=?", (request["item"],))
            return True
        if action == "clipboard_get":
            days = db.execute("SELECT days FROM bar_clipboard_settings").fetchone()[0]
            trim_clipboard(db, days, now)
            value = db.execute("SELECT text FROM bar_clipboard WHERE id=?", (request["item"],)).fetchone()
            if not value:
                raise ValueError("This clip has expired.")
            return value[0]
        if action == "tool":
            result = execute(db, request["tool"])
        else:
            raise ValueError("Unknown Punk Bar action.")
    if result.get("notice"):
        catalog.notices.wake.set()
    return result


def watch(catalog):
    helper = Path(__file__).resolve().parents[1].parent / "MacOS/whisperpunk-actions"
    if not helper.is_file():
        return
    while True:
        time.sleep(1)
        try:
            with closing(catalog.connect()) as db:
                days, generation = db.execute("SELECT days,updated FROM bar_clipboard_settings").fetchone()
            if not days:
                continue
            with subprocess.Popen([str(helper), "--watch-clipboard"], stdout=subprocess.PIPE,
                                  stderr=subprocess.DEVNULL) as process:
                try:
                    next_expiry = 0
                    while True:
                        now = time.time()
                        with closing(catalog.connect()) as db, db:
                            if db.execute("SELECT updated FROM bar_clipboard_settings").fetchone()[0] != generation:
                                break
                            if now >= next_expiry:
                                db.execute("PRAGMA secure_delete=ON")
                                trim_clipboard(db, days, now)
                                next_expiry = now + 60
                        if not select.select([process.stdout], [], [], 1)[0]:
                            continue
                        line = process.stdout.readline()
                        if not line:
                            raise OSError("Clipboard watcher exited")
                        value = json.loads(line)
                        with closing(catalog.connect()) as db, db:
                            db.execute("PRAGMA secure_delete=ON")
                            db.execute("BEGIN IMMEDIATE")
                            capture(db, value, time.time(), generation)
                finally:
                    if process.poll() is None:
                        process.terminate()
        except (OSError, ValueError, sqlite3.Error):
            time.sleep(5)
