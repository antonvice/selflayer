import base64
from contextlib import closing
from datetime import datetime
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import sys
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from gmail_triage import GmailTriage
from launcher_files import Catalog
from order_tracking import DAY, Orders, extract, extract_facts, next_slot


def message(text, subject="Your order has shipped", stamp=1_800_000_000):
    return {
        "id": "aa000000",
        "threadId": "bb000000",
        "internalDate": str(stamp * 1000),
        "labelIds": ["INBOX", "UNREAD"],
        "payload": {
            "mimeType": "text/html",
            "headers": [{"name": "Subject", "value": subject}],
            "body": {"data": base64.urlsafe_b64encode(text.encode()).decode()},
        },
    }


class OrderTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        root = Path(self.tmp.name)
        self.cat = Catalog(root / "index", [root])
        self.triage = GmailTriage(self.cat, root / "gmail")
        self.orders = Orders(self.cat, self.triage)
        self.link = '<a href="https://www.ups.com/track?tracknum=1Z1234567890">Track your package</a>'

    def test_html_carrier_and_item(self):
        (row,) = extract(
            message(
                self.link + '<a href="https://shop.test/products/foo">USB adapter</a>'
            )
        )
        self.assertEqual(
            (row["number"], row["carrier"], row["item"]),
            ("1Z1234567890", "UPS", "USB adapter"),
        )
        self.assertEqual(
            extract(message('<a href="javascript:alert(1)">Track package</a>')), []
        )

    def test_structured_parcel(self):
        payload = {
            "@type": "ParcelDelivery",
            "trackingNumber": "T12345678",
            "itemShipped": {"name": "Camera"},
            "deliveryAddress": {"addressLocality": "Austin", "addressCountry": "US"},
        }
        (row,) = extract(
            message(
                '<script type="application/ld+json">'
                + json.dumps(payload)
                + "</script>"
            )
        )
        self.assertEqual((row["item"], row["destination"]), ("Camera", "Austin, US"))

    def test_stale_replay_cannot_resurrect_or_regress_delivery(self):
        now = 1_800_000_000
        with closing(self.cat.connect()) as db, db:
            self.orders.ingest(db, message(self.link), now)
            self.orders.ingest(
                db,
                message("Your package arrived", "Delivered to your home", now + 1),
                now + 1,
            )
            self.orders.ingest(db, message(self.link), now + 5)
            self.assertEqual(
                json.loads(db.execute("SELECT data FROM shipments").fetchone()[0])[
                    "status"
                ],
                "Delivered",
            )
            self.orders.purge(db, now + 3 * DAY + 1)
            self.orders.ingest(db, message(self.link), now + 3 * DAY + 2)
            self.assertEqual(
                db.execute("SELECT count(*) FROM shipments").fetchone()[0], 0
            )

    def test_full_order_delivery_before_shipping_during_backfill(self):
        now = 1_800_000_000
        with closing(self.cat.connect()) as db, db:
            self.orders.ingest(
                db,
                message("Thank you", "Your order has been delivered", now + 1),
                now + 5 * DAY,
            )
            self.orders.ingest(db, message(self.link), now + 5 * DAY)
            self.assertEqual(
                db.execute("SELECT count(*) FROM shipments").fetchone()[0], 0
            )

    def test_future_delivery_does_not_expire_a_shipment(self):
        with closing(self.cat.connect()) as db, db:
            self.orders.ingest(
                db,
                message(self.link, "Your order is expected to be delivered tomorrow"),
                1_800_000_000,
            )
            self.assertNotIn(
                "delivered",
                json.loads(db.execute("SELECT data FROM shipments").fetchone()[0]),
            )

    def test_slots_obey_local_clock(self):
        for h, m, target, day in [
            (7, 59, 8, 5),
            (8, 0, 12, 5),
            (12, 0, 17, 5),
            (17, 0, 8, 6),
        ]:
            slot = next_slot(datetime(2026, 12, 5, h, m).timestamp())
            self.assertEqual(
                datetime.fromtimestamp(slot), datetime(2026, 12, day, target)
            )

    def test_qwen_must_quote_evidence(self):
        with patch(
            "studio_api.request",
            return_value={
                "choices": [
                    {
                        "message": {
                            "content": '{"item":"adapter","destination":"Berlin"}'
                        }
                    }
                ]
            },
        ):
            self.assertEqual(
                extract_facts("Order", "One adapter shipped."), {"item": "adapter"}
            )

    def test_read_mail_backfill_resumes_page_then_keeps_local_schedule(self):
        now = 1_800_000_000
        mailbox = "owner@example.org"
        with closing(self.cat.connect()) as db, db:
            db.execute("UPDATE triage_settings SET account=?", (self.triage.account_id(mailbox),))
        calls = []
        def api(path, params=None):
            if path == "/profile":
                return {"emailAddress":mailbox,"historyId":"100"}
            if path == "/messages":
                calls.append(params)
                return ({"messages":[{"id":"m1"}],"nextPageToken":"p2"} if not params.get("pageToken")
                        else {"messages":[{"id":"m2"}]})
            entry = message(self.link)
            entry["labelIds"] = ["INBOX"]  # Already read, but eligible for read-only Orders.
            return entry
        with patch.object(self.orders.gmail,"api",side_effect=api), patch.object(self.orders,"enrich",return_value={}):
            self.orders.tick(now)
            self.orders.tick(now+6)
        self.assertNotIn("is:unread",calls[0]["q"])
        self.assertEqual(calls[1]["pageToken"],"p2")
        self.assertEqual(calls[0]["q"],calls[1]["q"])
        state=self.orders.control()
        self.assertEqual(state["count"],1)
        self.assertEqual(state["due"],next_slot(now+6))
        self.assertEqual(state["status"],"Gmail up to date")

    def test_collect_removes_only_one_row_and_survives_resync(self):
        now=1_800_000_000
        mail=message(self.link+self.link.replace("1Z1234567890","1Z0987654321"))
        with closing(self.cat.connect()) as db,db:
            self.orders.ingest(db,mail,now)
        rows=self.orders.control(details=True)["rows"]
        self.assertEqual(len(rows),2)
        ident=rows[0]["id"]
        for _ in range(2):
            self.orders.control("collect",ident)
        with closing(self.cat.connect()) as db,db:
            self.orders.ingest(db,mail,now)
        remaining=self.orders.control(details=True)["rows"]
        self.assertEqual([r["id"] for r in remaining],[rows[1]["id"]])
        with self.assertRaises(ValueError):
            self.orders.control("collect","*")

    def test_item_and_order_number_from_shipment_update(self):
        m = message("<div>Order 12345</div><div>Updated order （ 1 ）</div>"
                    "<div>Wide-leg sweatpants</div><div>Blue/M × 1</div>"
                    "<p>Tracking Number: XY12345678CN</p>", subject="Shipment status updated")
        (row,) = extract(m)
        self.assertEqual((row["item"], row["order"], row["number"]),
                         ("Wide-leg sweatpants", "12345", "XY12345678CN"))

    def test_shop_parcels_merge_with_gmail_and_respect_collection(self):
        from shop_orders import import_page
        now = 1_800_000_000
        record = {"id":"order-1", "label":"#123", "seller":{"name":"Example store"},
                  "fulfillment":{"events":[{"type":"delivered"}, {"type":"in_transit",
                    "tracking_number":"1Z1234567890", "carrier":"UPS",
                    "occurred_at":datetime.fromtimestamp(now).astimezone().isoformat()}]}}
        page = {"orders":[record]}
        with closing(self.cat.connect()) as db, db:
            self.orders.ingest(db, message(self.link, stamp=now-60), now)
            import_page(db, page, now)
        (row,) = self.orders.control(details=True)["rows"]
        self.assertEqual((row["status"], row["thread"], row["source"]), ("In transit","bb000000","Shop"))
        self.assertFalse(row.get("delivered"))
        self.orders.control("collect", row["id"])
        with closing(self.cat.connect()) as db, db:
            import_page(db,page,now+60)
        self.assertEqual(self.orders.control()["count"], 0)

    def test_shop_sync_persists_cursor_then_finishes_without_gmail(self):
        now = 1_800_000_000
        self.orders.shop.connected()
        pages = [{"orders":[], "pagination":{"has_next_page":True, "next_cursor":"two"}},
                 {"shipments":[{"id":"standalone", "tracking_number":"XY12345678CN",
                                "status":"in_transit"}], "pagination":{"has_next_page":False}}]
        with patch.object(self.orders.shop, "cli", side_effect=pages) as cli:
            self.orders.tick(now)
            self.orders.tick(now+6)
        self.assertEqual(cli.call_args.args[-2:], ("--cursor","two"))
        state = self.orders.control(details=True)
        self.assertEqual((state["count"],state["shop"]["status"]), (1,"Up to date"))
