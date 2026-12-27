"""Read a buyer's shipments through Shopify's official CLI and device approval page."""
from contextlib import closing
from datetime import datetime
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import threading
from urllib.parse import urlsplit


def timestamp(value):
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00")).timestamp()
    except (ValueError, AttributeError, OverflowError):
        return 0


def https(value):
    if not isinstance(value, str):
        return ""
    try:
        u = urlsplit(value)
        return value if u.scheme == "https" and u.hostname and not u.username and not u.password else ""
    except ValueError:
        return ""


def digest(value):
    return hashlib.sha256(value.encode()).hexdigest()


def save_shipment(db, stable, fields, stamp):
    key = digest(stable)
    if db.execute("SELECT 1 FROM expired_shipments WHERE id=?", (key,)).fetchone():
        return
    saved = db.execute("SELECT updated,data FROM shipments WHERE id=?", (key,)).fetchone()
    updated, old = (saved[0], json.loads(saved[1])) if saved else (0, {})
    merged = dict(old)
    for name, value in fields.items():
        if value and (not old.get(name) or stamp >= max(old.get("carrierTime", 0), old.get("mailTime", 0))):
            merged[name] = value
    if fields.get("delivered"):
        merged["delivered"] = min(old.get("delivered") or fields["delivered"], fields["delivered"])
    if merged.get("delivered"):
        merged["status"] = "Delivered"
    db.execute("INSERT OR REPLACE INTO shipments VALUES(?,?,?)",
               (key, max(updated, stamp), json.dumps(merged)))


def import_page(db, data, now):
    for order in [*data.get("orders", []), *data.get("shipments", [])]:
        oid = str(order.get("id") or "")
        if not oid:
            continue
        stable = "shop:" + oid
        merchant = (order.get("seller") or {}).get("name")
        items = [line.get("item", {}).get("title") for line in order.get("line_items", [])]
        title = ", ".join(s for s in items if s)[:500]
        fulfillment = order.get("fulfillment") or {}
        events = fulfillment.get("events") or []
        if not events and (order.get("tracking_number") or order.get("tracking_url")):
            events = [order]
        tracked = [e for e in events if e.get("tracking_number") or https(e.get("tracking_url"))]
        base = dict(subject=title or order.get("label") or "Shop order", item=title,
                    merchant=merchant, order=order.get("label"), shopUrl=https(order.get("permalink_url")),
                    source="Shop")
        # An untracked service line (e.g. order protection) cannot complete a physical parcel.
        if tracked:
            db.execute("DELETE FROM shipments WHERE id=?", (digest(stable),))
        if db.execute("SELECT 1 FROM expired_shipments WHERE id=?", (digest(stable),)).fetchone():
            continue
        for event in tracked or [{}]:
            number = str(event.get("tracking_number") or "").strip().upper()
            url = https(event.get("tracking_url"))
            if event:
                raw_status = event.get("status") or event.get("type") or "Tracking available"
            else:
                raw_status = order.get("delivery_status") or order.get("status") or "Awaiting tracking"
            status = str(raw_status).replace("_", " ").capitalize()
            stamp = timestamp(event.get("occurred_at"))
            observed = stamp or timestamp(order.get("placed_at")) or now
            delivered = status.lower() == "delivered"
            # A delivered result without a timestamp starts its grace period at first observation.
            fields = dict(base, number=number, url=url, carrier=event.get("carrier"), status=status,
                          carrierTime=observed, delivered=(stamp or now) if delivered else 0)
            save_shipment(db, number or url or stable, fields, observed)


class ShopError(RuntimeError):
    pass


class ShopOrders:
    def __init__(self, catalog, next_slot):
        self.catalog, self.next_slot = catalog, next_slot
        self.auth_lock = threading.Lock()
        with closing(catalog.connect()) as db, db:
            db.execute("""CREATE TABLE IF NOT EXISTS shop_sync(
                id INTEGER PRIMARY KEY CHECK(id=1), enabled INTEGER DEFAULT 0,
                due REAL DEFAULT 0, cursor TEXT DEFAULT '', status TEXT DEFAULT 'Disconnected')""")
            db.execute("INSERT OR IGNORE INTO shop_sync(id) VALUES(1)")

    @staticmethod
    def state(db):
        return dict(db.execute("SELECT enabled,status FROM shop_sync WHERE id=1").fetchone())

    def cli(self, *args, timeout=35):
        here = Path(__file__).resolve().parent
        cli = here / "shop-cli/bin/shop.mjs"
        if not cli.is_file():
            cli = here.parent / "node_modules/@shopify/shop/bin/shop.mjs"
        nodes = [shutil.which("node"), "/opt/homebrew/bin/node", "/usr/local/bin/node",
                 Path.home() / ".local/share/fnm/aliases/default/bin/node"]
        node = next((str(p) for p in nodes if p and os.access(p, os.X_OK)), None)
        if not node or not cli.is_file():
            raise ShopError("Shop needs Node.js and the bundled Shop client.")
        auth = self.catalog.store.parent / "Shop"
        auth.mkdir(mode=0o700, exist_ok=True)
        result = subprocess.run([node, str(cli), *args], cwd=auth, env={
            **os.environ, "SHOP_AUTH_FILE": str(auth / "credentials.json")
        }, capture_output=True, timeout=timeout)
        try:
            envelope = json.loads(result.stdout)
        except ValueError:
            raise ShopError("Shop client unavailable") from None
        if result.returncode or not envelope.get("ok"):
            raise ShopError(envelope.get("error", {}).get("code", "Shop request failed"))
        return envelope["data"]

    def login(self, wait):
        return self.cli("account", "login", "--device-name", "Selflayer", "--wait", str(wait), timeout=wait + 35)

    def connect(self):
        if not self.auth_lock.acquire(blocking=False):
            return
        try:
            data = self.login(0)
            if data.get("signed_in"):
                self.connected()
                self.auth_lock.release()
                return
            url = https(data.get("pending", {}).get("verification_uri_complete"))
            if not url or urlsplit(url).hostname != "accounts.shop.app":
                raise ShopError("Shop did not return a sign-in page")
            subprocess.run(["/usr/bin/open", url], check=True, timeout=8)
            threading.Thread(target=self.finish_login, daemon=True).start()
        except Exception:
            self.auth_lock.release()
            raise

    def connected(self):
        with closing(self.catalog.connect()) as db, db:
            db.execute("UPDATE shop_sync SET enabled=1,cursor='',due=0,status='Checking orders'")

    def finish_login(self):
        try:
            if self.login(180).get("signed_in"):
                self.connected()
        except (OSError, RuntimeError, ValueError, subprocess.SubprocessError):
            pass
        finally:
            self.auth_lock.release()

    def disconnect(self):
        with self.auth_lock:
            self.cli("account", "logout")
            with closing(self.catalog.connect()) as db, db:
                db.execute("UPDATE shop_sync SET enabled=0,cursor='',due=0,status='Disconnected'")

    def tick(self, now):
        with closing(self.catalog.connect()) as db:
            state = db.execute("SELECT * FROM shop_sync WHERE id=1").fetchone()
        if not state["enabled"] or state["due"] > now:
            return
        cursor = state["cursor"]
        args = ["order", "search", "--status", "all", "--limit", "10"]
        if cursor:
            args += ["--cursor", cursor]
        try:
            data = self.cli(*args)
            page = data.get("pagination", {})
            more = page.get("next_cursor") or page.get("end_cursor") or page.get("cursor")
            if page.get("has_next_page") and (not more or more == cursor):
                raise ShopError("Unexpected Shop cursor")
            more = more if page.get("has_next_page") else ""
            with closing(self.catalog.connect()) as db, db:
                db.execute("BEGIN IMMEDIATE")
                if not self.state(db)["enabled"]:
                    return
                import_page(db, data, now)
                db.execute("UPDATE shop_sync SET cursor=?,due=?,status=?",
                           (more, now + 5 if more else self.next_slot(now),
                            "Importing orders" if more else "Up to date"))
        except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as exc:
            signin = str(exc) == "auth_required"
            with closing(self.catalog.connect()) as db, db:
                db.execute("UPDATE shop_sync SET enabled=?,due=?,status=? WHERE enabled=1",
                           (not signin, self.next_slot(now), "Reconnect Shop" if signin else "Check failed · retry next run"))
