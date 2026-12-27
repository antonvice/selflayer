from contextlib import closing
from pathlib import Path
import sys
import tempfile
import time
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from launcher_files import Catalog
import punkbar
import workflow_recipes


class PunkBarTests(unittest.TestCase):
    def setUp(self):
        storage = tempfile.TemporaryDirectory()
        self.addCleanup(storage.cleanup)
        self.root = Path(storage.name)
        self.catalog = Catalog(self.root / "index", [self.root])

    def bar(self, action, **options):
        return punkbar.command(self.catalog, {"action": action, **options})

    def test_favorites_aliases_and_selection_survive_reopen(self):
        file = {"id": 1, "kind": "document", "name": "Schedule.pdf", "path": "/fixture/Schedule.pdf"}
        self.bar("pin", row=file, value=True)
        self.bar("alias", row=file, value="  WK  ")
        self.bar("chosen", row=file)
        self.catalog = Catalog(self.root / "index", [self.root])
        saved = self.bar("state")["saved"]["document:1"]
        self.assertTrue(saved["pinned"])
        self.assertEqual(saved["alias"], "wk")
        self.assertGreater(saved["rank"], 0)
        with self.assertRaisesRegex(ValueError, "already exists"):
            self.bar("alias", row={**file, "id": 2}, value="wk")
        self.assertNotIn("document:2", self.bar("state")["saved"])

    def test_quicklinks_and_snippet_payloads(self):
        with self.assertRaises(ValueError):
            self.bar("save_item", kind="quicklink", name="Unsafe", value="javascript:alert(1)")
        self.bar("save_item", kind="quicklink", name="Docs", value="https://example.org/docs")
        self.bar("save_item", kind="snippet", name="Greeting", value="Hi\n  ")
        link, snippet = self.bar("state")["items"]
        self.assertEqual(link["preview"], "https://example.org/docs")
        self.assertEqual(snippet["preview"], "Copy snippet")
        self.bar("pin", row=snippet, value=True)
        self.assertEqual(self.bar("get_item", item=snippet["id"])["content"], "Hi\n  ")
        self.bar("delete_item", item=snippet["id"])
        self.assertFalse(self.bar("state")["saved"])

    def test_clipboard_off_stale_generation_dedup_expiry_and_clear(self):
        now = time.time()
        def capture(value, stamp=now, generation=None):
            with closing(self.catalog.connect()) as db, db:
                punkbar.capture(db, value, stamp, generation)
        capture("Ignored")
        self.assertEqual(self.bar("clipboard"), {"days": 0, "rows": []})
        self.bar("clipboard_retention", days=1)
        capture("Ignored from previous session", generation=0)
        capture("Previous day", now - 86401)
        capture("First copy")
        capture("First copy")
        capture("Second copy")
        found = self.bar("clipboard", query="first")
        self.assertEqual([r["name"] for r in found["rows"]], ["First copy"])
        self.assertEqual(len(self.bar("clipboard")["rows"]), 2)
        item = found["rows"][0]["id"]
        self.assertEqual(self.bar("clipboard_get", item=item), "First copy")
        self.bar("clipboard_remove", item=item)
        with self.assertRaisesRegex(ValueError, "expired"):
            self.bar("clipboard_get", item=item)
        self.bar("clipboard_retention", days=0)
        self.assertEqual(self.bar("clipboard")["rows"], [])

    def test_same_command_validation_and_result_for_workflow(self):
        tool = {"id": "convert", "args": {"expression": "32 °F to °C"}}
        self.assertEqual(self.bar("tool", tool=tool)["text"], "0 °C")
        self.assertEqual(punkbar.convert("1 GiB to MiB"), "1024 MiB")
        for invalid in ({"id": "convert", "args": {"amount": "5"}},
                        {"id": "convert", "args": {"expression": "10 km to kg"}},
                        {"id": "shell", "args": {"command": "whoami"}}):
            with self.assertRaises(ValueError):
                self.bar("tool", tool=invalid)
        plan = dict(title="Freeze point", trigger="schedule", minutes=5, source="none",
                    query="", message="Conversion", enabled=True, tool=tool)
        workflow_recipes.save(self.catalog, None, 0, plan, now=0)
        workflow_recipes.tick(self.catalog, 300)
        workflow_recipes.tick(self.catalog, 300)
        with closing(self.catalog.connect()) as db:
            notices = db.execute("SELECT detail FROM index_notices").fetchall()
            self.assertEqual([r[0] for r in notices], ["Conversion · 0 °C"])
            self.assertEqual(db.execute("SELECT count(*) FROM workflow_runs").fetchone()[0], 1)

    def test_link_arguments_remain_in_the_url_and_snippet_expansion_is_local(self):
        from datetime import datetime

        self.bar("save_item", kind="quicklink", name="Web Search", value="https://example.org/search?q={query}")
        link = self.bar("state")["items"][0]
        self.assertTrue(link["parameterized"])
        self.assertEqual(self.bar("quicklink_target", item=link["id"], query="A & B/?#"),
                         "https://example.org/search?q=A%20%26%20B%2F%3F%23")
        for injection in ("https://{query}.example.org/", "https://name@example.org/a", "https://ok.test\\@other.test/a", "~/Desktop/{query}"):
            with self.assertRaises(ValueError):
                self.bar("save_item", kind="quicklink", name="Invalid", value=injection)
        self.assertEqual(punkbar.render_snippet("{{date}} {{time}} {{other}}", datetime(2026, 12, 6, 15, 30)),
                         "2026-12-06 15:30 {{other}}")

    def test_notes_and_calculations_are_searchable_after_reopen(self):
        note = self.bar("save_note", name="Fixture plan", value="Review the budget")
        self.bar("chosen", row=note)
        self.bar("calculation_save", expression="2+2", result="4")
        self.bar("calculation_save", expression="2+2", result="4")
        self.catalog = Catalog(self.root / "index", [self.root])
        self.assertEqual(self.bar("notes_search", query="BUDGET plan"), [note])
        self.assertEqual(len(self.bar("calculations", query="+2")), 1)
        self.assertGreater(self.bar("state")["saved"][f"note:{note['id']}"]["used"], 0)
        note = self.bar("save_note", item=note["id"], name="Updated", value="")
        self.assertEqual(self.bar("get_note", item=note["id"])["content"], "")
        self.bar("delete_note", item=note["id"])
        self.assertEqual(self.bar("notes_search", query=""), [])
        self.assertFalse(self.bar("state")["saved"])
