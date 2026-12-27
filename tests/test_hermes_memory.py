import asyncio
import importlib.util
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("selflayer_memory", ROOT / "integrations/hermes/selflayer-memory/__init__.py")
plugin = importlib.util.module_from_spec(spec)
spec.loader.exec_module(plugin)


class TelegramMemory(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        home = Path(folder.name)
        self.home = patch.object(Path, "home", return_value=home)
        self.home.start()
        self.addCleanup(self.home.stop)
        grants = home / "Library/Application Support/Selflayer/Brain/grants"
        grants.mkdir(parents=True)
        self.grant = grants / "hermes-telegram-123456.json"
        self.grant.touch()
        self.owner = dict(user_id="123456", chat_id="123456", chat_type="dm")

    def test_admission_requires_private_owner_and_current_grant(self):
        self.assertEqual(plugin.client_for(self.owner, "telegram"), "hermes-telegram-123456")
        for source in [dict(self.owner, user_id="654321"), dict(self.owner, chat_type="group"),
                       dict(self.owner, chat_id="-100"), {"chat_type": "dm"}]:
            self.assertIsNone(plugin.client_for(source, "telegram"))
        self.assertIsNone(plugin.client_for(self.owner, "discord"))
        self.grant.unlink()
        self.assertIsNone(plugin.client_for(self.owner, "telegram"))

    def test_explicit_recall_and_normal_chat(self):
        with patch.object(plugin, "read", return_value={"status": "ok", "results": [
            {"excerpt": "Copper mango", "effective_from": "2026-12-12"}]}) as read:
            def incoming(text):
                return asyncio.run(plugin.incoming(source=self.owner, platform="telegram", text=text))
            self.assertIsNone(incoming("Tell me a joke"))
            read.assert_not_called()
            self.assertIn("Copper mango", incoming("From my notes, what is the marker?")["reply"])
            read.assert_called_once_with("hermes-telegram-123456", "recall", {"query": "what is the marker", "limit": 3})

    def test_conflicts_and_empty_results(self):
        with patch.object(plugin, "read", side_effect=[
            {"status": "conflict", "results": [{"text": "A", "effective_from": "Monday", "conflicts_with": "other"}]},
            {"text": "B", "effective_from": "Tuesday"}]):
            reply = plugin.command("marker", source=self.owner, platform="telegram")
            self.assertIn("Conflicting", reply)
            self.assertIn("B (Tuesday)", reply)
        with patch.object(plugin, "read", return_value={"status": "unknown", "results": []}):
            self.assertIn("No matching", plugin.command("marker", source=self.owner, platform="telegram"))

    def test_calendar_bypasses_model_only_for_owner_and_read_questions(self):
        with patch.object(plugin, "agenda",return_value="Today at 10") as agenda:
            def ask(text,src=None):
                return asyncio.run(plugin.incoming(source=src or self.owner,platform="telegram",text=text))
            q="What do I have on the calendar today"
            self.assertIsNone(ask(q,dict(self.owner,chat_type="group")))
            self.assertIsNone(ask("Delete my calendar today"))
            agenda.assert_not_called()
            self.assertEqual(ask(q)["reply"],"Today at 10")
            agenda.assert_called_once_with("hermes-telegram-123456","today")
            self.assertEqual(ask("Что у меня в календаре завтра?")["action"],"handled")
            self.assertEqual(agenda.call_args.args[-1],"tomorrow")

    def test_agenda_shows_event_times_and_does_not_invent_empty_days(self):
        import io
        import json
        def format_reply(data):
            with patch("socket.socket") as create:
                conn=create.return_value.__enter__.return_value
                conn.makefile.return_value=io.BytesIO(json.dumps(data).encode())
                text=plugin.agenda("hermes-telegram-123456","today")
                self.assertEqual(json.loads(conn.sendall.call_args.args[0])["calendar"],"today")
                return text
        day=dict(access="ready",start="Tue, Dec 8",zone="America/New_York")
        response=format_reply(dict(day,rows=[dict(time="10 AM – 11 AM",title="Demo",notes="secret")],count=1))
        self.assertIn("10 AM – 11 AM — Demo",response)
        self.assertNotIn("secret",response)
        self.assertIn("No events",format_reply(dict(day,rows=[],count=0)))
        self.assertIn("System Settings",format_reply(dict(access="denied",rows=[])))
        self.assertIn("unavailable",format_reply(dict(error="unavailable")))
