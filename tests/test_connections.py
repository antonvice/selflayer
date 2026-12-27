import hashlib
import json
from pathlib import Path
import sqlite3
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import connections as access


class AccessTests(unittest.TestCase):
    def setUp(self):
        scratch = tempfile.TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        root = Path(scratch.name)
        paths = patch.multiple(access, SEARCH=root / "settings.db", SUPPORT=root, GMAIL=root)
        paths.start()
        self.addCleanup(paths.stop)
        state = dict(gateway="running", telegram="connected", configured=True,
                     connected=True, calendar=False)
        bridge = patch.object(access.hermes_memory, "status", return_value=state)
        bridge.start()
        self.addCleanup(bridge.stop)

    def setup_mail(self):
        db = sqlite3.connect(access.SEARCH)
        db.executescript("""
            CREATE TABLE triage_settings(id, account, status, enabled, mode);
            CREATE TABLE shop_sync(id, enabled, status);
            INSERT INTO shop_sync VALUES(1,0,'Reconnect Shop');
            CREATE TABLE bar_clipboard_settings(id, days);
            INSERT INTO bar_clipboard_settings VALUES(1,0);
        """)
        db.execute("INSERT INTO triage_settings VALUES(1,?,?,1,'sort')",
                   (hashlib.sha256(b"owner@example.org").hexdigest(), "private run details"))
        db.commit()
        db.close()
        access.Gmail(access.GMAIL).path.write_text(json.dumps(
            dict(scope=access.SCOPE, refresh_token="private-token")))

    def test_missing_store_is_not_created(self):
        self.assertEqual(access.snapshot()["gmail"], "unknown")
        self.assertFalse(access.SEARCH.exists())

    def test_overview_is_local_and_redacted(self):
        self.setup_mail()
        with patch.object(access.Gmail, "api") as google, patch.object(access, "folders") as folders:
            before = access.SEARCH.read_bytes()
            status = access.snapshot()
            google.assert_not_called()
            folders.assert_not_called()
            self.assertEqual(before, access.SEARCH.read_bytes())
        self.assertEqual(status, dict(gmail="configured", tabs="unconfigured", shop="denied",
                         clipboard="off", triage="enabled", hermes="running", telegram="connected",
                         bridge="enabled", agenda="off"))

    def test_explicit_gmail_check_is_account_bound(self):
        self.setup_mail()
        with patch.object(access.Gmail, "api", return_value={"emailAddress":"Owner@example.org"}) as google:
            self.assertEqual(access.gmail_status(True), "ready")
            google.assert_called_once_with("/profile")
            google.return_value = {"emailAddress":"other@example.org"}
            self.assertEqual(access.gmail_status(True), "denied")
            google.side_effect = access.GmailError(401, "private detail")
            self.assertEqual(access.gmail_status(True), "denied")
