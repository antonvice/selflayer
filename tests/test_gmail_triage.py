from contextlib import closing
import base64
from pathlib import Path
import sqlite3
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from gmail_connector import GmailError
from studio_api import StudioError
from gmail_triage import CATEGORIES, ROLE, MODEL, REVIEW_MODEL, InboxSorter, GmailTriage, inspect_message, plan, search_mail
from launcher_files import Catalog

MAILBOX = "owner@example.org"
TARGET = "a000000000000001"
THREAD = "a000000000000003"


def message(kind="receipt", headers=(), labels=("INBOX","UNREAD")):
    return {"id": TARGET, "labelIds": labels, "payload": {"mimeType": "text/plain",
        "headers": [{"name": k, "value": v} for k,v in [
            ("From", "Generated Fixture <sender@example.net>"),
            ("Authentication-Results", "mx.google.com; dmarc=pass header.from=example.net"),
            ("Message-ID", "<fixture@example.net>"), ("Subject", kind), *headers]],
        "body": {"data": base64.urlsafe_b64encode(b"Generated fixture with no sensitive data.").decode()}}}


def decision(category, confidence=.97):
    def answer(state, questions):
        key, choices, label = ("category", CATEGORIES, category) if "category" in questions else ("resume", ROLE, "applied_ai")
        return {"model": "glide-0.8b", "answers": {
            key: {"type": "choice", "choice": label,
                  "probabilities": {c: confidence if c == label else (1 - confidence) / (len(choices)-1) for c in choices}},
            "attention": {"type": "noul", "noul": .1},
            "direct_reply": {"type": "noul", "noul": .94}}}
    return answer


def review(category, confidence=.97):
    return {**decision(category, confidence)({}, {"category": {}}), "model": REVIEW_MODEL}


class FakeGmail:
    def __init__(self, candidate):
        self.thread = {"messages": [candidate]}
        self.writes = []
        self.searches = []
        self.history_error = None
        self.send_error = False
        self.labels = [{"name": "Receipts", "id": "Label_1"}]

    def api(self, path, params=None, body=None):
        if body is not None:
            self.writes.append((path, body))
            if path == "/messages/send" and self.send_error:
                raise TimeoutError()
            return {"id": "Label_1" if path == "/labels" else TARGET}
        if path == "/profile":
            return {"emailAddress": MAILBOX, "historyId": "110"}
        if path == "/messages":
            self.searches.append(dict(params))
            return {"messages": [{"id": TARGET, "threadId": THREAD}]}
        if path == "/history":
            if self.history_error:
                raise self.history_error
            return {"historyId": "110", "history": [] if params["startHistoryId"] == "110" else
                [{"id": "108", "messagesAdded": [{"message": {"id": TARGET, "threadId": THREAD}}]}]}
        if path == "/threads/" + THREAD:
            return self.thread
        if path == "/labels":
            return {"labels": self.labels}
        raise AssertionError(path)


class TriageTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.catalog = Catalog(self.root / "index", [self.root])

    def test_sort_does_not_promote_credential_requests_as_security_alerts(self):
        for body, category in [
            ("Reply to this message with your password.", "review"),
            ("Срочно ответьте на письмо, указав пароль и код из СМС.", "review"),
            ("Never share your password. Review your recent login.", "security"),
            ("Никому не сообщите пароль. Проверьте вход.", "security"),
        ]:
            mail = {"state": {"email": {"current_message_text": body}}}
            result = plan(mail, decision("security"), sort_only=True)
            self.assertEqual(result["category"], category)
            self.assertEqual(result["important"], category == "security")

    def setup_flow(self, category, mode="preview", candidate=None, decide=None):
        self.gmail = FakeGmail(candidate or message(category))
        flow = GmailTriage(self.catalog, self.root / "triage", gmail=self.gmail,
                           decide=decide or decision(category), mac=lambda *args: False)
        if mode == "sort":
            self.worker = Mock()
            self.worker.poll.return_value = None
            def start(sorter):
                sorter.worker = self.worker
                sorter.ticket = "fixture"
            for mock in [patch.object(InboxSorter, "start", start), patch.object(InboxSorter, "check_provider")]:
                mock.start()
                self.addCleanup(mock.stop)
            def studio(path, payload, **kwargs):
                self.assertEqual(path, "/v1/systemone")
                self.assertEqual(payload["model"], MODEL)
                self.assertEqual(payload["state"]["_ticket"], "fixture")
                self.assertIn("utterance", payload["state"])
                self.assertNotIn("resume", payload["questions"])
                return flow.decide(payload["state"], payload["questions"])
            mock = patch("gmail_triage.studio_api.request", side_effect=studio)
            mock.start()
            self.addCleanup(mock.stop)
        with closing(self.catalog.connect()) as db, db:
            db.execute("UPDATE triage_settings SET account=?,history='100'",
                       (flow.account_id(MAILBOX),))
        flow.control("triage_" + mode)
        flow.control("triage_enable")
        return flow

    def test_quiet_sort_stops_glide_on_failure_without_writing(self):
        def unavailable(state, questions):
            raise StudioError("Unavailable")
        flow = self.setup_flow("receipt", "sort", decide=unavailable)
        flow.tick(100)
        self.worker.terminate.assert_called_once()
        self.worker.wait.assert_called_once()
        self.assertEqual(self.gmail.writes, [])
        self.assertEqual(flow.control()["due"], 3700)

    def test_quiet_sort_skips_loading_for_read_mail(self):
        flow = self.setup_flow("receipt", "sort", candidate=message(labels=("INBOX",)))
        with patch.object(InboxSorter, "start") as start:
            flow.tick(100)
            start.assert_not_called()
        self.assertEqual(self.gmail.writes, [])

    def test_confident_glide_skips_nemotron(self):
        flow = self.setup_flow("receipt", "sort")
        with patch.object(InboxSorter, "review") as second:
            flow.tick(100)
            second.assert_not_called()
        self.assertEqual(self.gmail.writes[-1][1], {"addLabelIds": ["Label_1"]})

    def test_uncertain_glide_routes_once_and_stays_silent(self):
        flow = self.setup_flow("order", "sort", decide=decision("order", .55))
        with patch.object(InboxSorter, "review", return_value=review("event")) as second:
            flow.tick(100)
            flow.tick(3700)
            second.assert_called_once()
        self.assertEqual(self.gmail.writes, [("/labels", {"name":"Events"}),
                         (f"/messages/{TARGET}/modify", {"addLabelIds":["Label_1"]})])
        with closing(self.catalog.connect()) as db:
            self.assertEqual(db.execute("SELECT count(*) FROM index_notices").fetchone()[0], 0)
            self.assertIn("Nemotron resolved 1/1", db.execute("SELECT result FROM workflow_runs ORDER BY id LIMIT 1").fetchone()[0])

    def test_second_pass_preserves_review_guards(self):
        mail = inspect_message({"messages":[message()]}, TARGET, MAILBOX)
        mail["state"]["email"]["current_message_text"] = "Please send your password."
        for result in [review("security"), review("spam", .90), review("order", .52),
                       review("review"), {**review("event"), "model":"wrong"},
                       {"model": REVIEW_MODEL, "answers":{"category":None}}]:
            with self.subTest(result=result), patch.object(InboxSorter, "__call__", side_effect=decision("review")), \
                    patch.object(InboxSorter, "review", return_value=result):
                self.assertEqual(InboxSorter().sort(mail), {"category":"review","important":False,"variant":None})

    def test_review_reuses_worker_and_closes_on_timeout(self):
        import json
        sorter = InboxSorter()
        item = inspect_message({"messages":[message()]}, TARGET, MAILBOX)
        with patch.object(InboxSorter, "__call__", side_effect=decision("review")), \
                patch("gmail_triage.subprocess.Popen") as popen, \
                patch("gmail_triage.select.select", side_effect=[([1],[],[]),([],[],[])]):
            worker = popen.return_value
            worker.poll.return_value = None
            worker.stdout.readline.return_value = json.dumps(review("order"))
            self.assertEqual(sorter.sort(item)["category"], "order")
            self.assertEqual(sorter.sort(item)["category"], "review")
            self.assertEqual(sorter.sort(item)["category"], "review")
            sorter.close()
            popen.assert_called_once()
            worker.terminate.assert_called_once()
            worker.wait.assert_called_once()
            self.assertEqual((sorter.reviewed, sorter.resolved, sorter.failed), (3, 1, 2))

    def test_mail_read_during_second_pass_is_not_modified(self):
        flow = self.setup_flow("review", "sort")
        def read_during_review(*_):
            self.gmail.thread["messages"][0]["labelIds"] = ["INBOX"]
            return review("bill")
        with patch.object(InboxSorter, "review", side_effect=read_during_review) as second:
            flow.tick(100)
            second.assert_called_once()
        self.assertEqual(self.gmail.writes, [])

    def test_sort_refuses_changed_provider_before_sending(self):
        with patch("gmail_triage.sqlite3.connect") as connect, patch("gmail_triage.studio_api.request") as request:
            connect.return_value.execute.return_value.fetchone.return_value = ("https://example.org/v1",)
            with self.assertRaisesRegex(RuntimeError, "local GLiDE"):
                InboxSorter()({}, {})
            request.assert_not_called()

    def test_quiet_sort_rejects_wrong_model(self):
        flow = self.setup_flow("bill", "sort", decide=lambda *_: {"model": "other", "answers": {}})
        flow.tick(100)
        self.assertEqual(self.gmail.writes, [])
        self.worker.terminate.assert_called_once()

    def test_quiet_sort_only_adds_labels_once_an_hour_without_notices(self):
        flow = self.setup_flow("bill", "sort")
        flow.mac = lambda *_: self.fail("Sort must not create reminders")
        self.gmail.history_error = AssertionError("Sort must not read old history")
        flow.tick(100)
        self.worker.terminate.assert_called_once()
        self.worker.wait.assert_called_once()
        self.assertEqual(self.gmail.searches[0]["labelIds"], ["INBOX", "UNREAD"])
        self.assertEqual(self.gmail.writes, [("/labels", {"name":"Bills"}),
                         (f"/messages/{TARGET}/modify", {"addLabelIds":["Label_1", "IMPORTANT"]})])
        self.assertEqual(flow.control()["due"], 3700)
        flow.tick(3699)
        self.assertEqual(len(self.gmail.searches), 1)
        flow.tick(3700)
        self.assertEqual(len(self.gmail.searches), 2)
        self.assertEqual(len(self.gmail.writes), 2)
        with closing(self.catalog.connect()) as db:
            self.assertEqual(db.execute("SELECT count(*) FROM index_notices").fetchone()[0], 0)
            self.assertFalse(db.execute("SELECT 1 FROM workflow_runs WHERE notice IS NOT NULL").fetchone())

    def test_quiet_sort_never_sends_drafts_trashes_or_removes_inbox(self):
        for kind in ("job", "spam", "scam"):
            with self.subTest(kind=kind):
                flow = self.setup_flow(kind, "sort")
                with closing(self.catalog.connect()) as db, db:
                    db.execute("DELETE FROM triage_messages")
                flow.tick(100)
                self.assertTrue(self.gmail.writes)
                for path, body in self.gmail.writes:
                    self.assertIn(path, ["/labels", f"/messages/{TARGET}/modify"])
                    if path.endswith("/modify"):
                        self.assertEqual(list(body), ["addLabelIds"])
                        self.assertNotIn("SPAM", body["addLabelIds"])

    def test_quiet_sort_rechecks_live_unread_and_inbox_before_modifying(self):
        for labels in (["INBOX"], ["UNREAD"], ["UNREAD","INBOX","SENT"]):
            flow = self.setup_flow("receipt", "sort")
            def change(state, questions):
                self.gmail.thread["messages"][0]["labelIds"] = labels
                return decision("receipt")(state, questions)
            flow.decide = change
            flow.tick(100)
            self.assertEqual(self.gmail.writes, [])
            self.assertEqual(flow.control()["due"],3700)

    def test_already_read_message_skips_classifier_and_all_writes(self):
        flow=self.setup_flow("scam","apply",candidate=message(labels=("INBOX",)))
        flow.decide=lambda *_: self.fail("A read message reached the classifier")
        flow.tick(100)
        self.assertEqual(self.gmail.writes,[])

    def test_mark_read_during_classification_skips_apply(self):
        flow=self.setup_flow("scam","apply")
        def mark_read(state,questions):
            self.gmail.thread["messages"][0]["labelIds"]=["INBOX"]
            return decision("scam")(state,questions)
        flow.decide=mark_read
        flow.tick(100)
        self.assertEqual(self.gmail.writes,[])

    def test_schedule_preview_records_category_without_gmail_writes(self):
        flow = self.setup_flow("receipt")
        flow.tick(100)
        state = flow.control()
        self.assertEqual(state["status"], "Previewed 1 · 0 important · Receipts 1")
        self.assertEqual(state["due"], 400)
        self.assertEqual(self.gmail.writes, [])
        with closing(self.catalog.connect()) as db:
            self.assertEqual(db.execute("SELECT workflow,trigger,matches FROM workflow_runs").fetchone()[:],
                             ("triage", "schedule", 1))

    def test_applies_receipt_once_and_keeps_the_history_cursor(self):
        flow = self.setup_flow("receipt", "apply")
        flow.tick(100)
        self.assertEqual(self.gmail.writes, [(f"/messages/{TARGET}/modify", {"addLabelIds": ["Label_1"]})])
        flow.tick(400)
        self.assertEqual(len(self.gmail.writes), 1)

    def test_high_confidence_scam_is_trashed_and_low_confidence_is_review_only(self):
        flow = self.setup_flow("scam", "apply", decide=decision("scam", .85))
        flow.tick(100)
        self.assertIn(("/labels", {"name": "Needs Review"}), self.gmail.writes)
        self.assertFalse(any(path.endswith("/trash") for path,_ in self.gmail.writes))
        with closing(self.catalog.connect()) as db, db:
            db.execute("UPDATE triage_messages SET done=0")
        flow.decide = decision("scam")
        flow.tick(400)
        self.assertIn((f"/messages/{TARGET}/trash", {}), self.gmail.writes)

    def test_no_reply_when_thread_has_sent_or_draft_or_reply_to_differs(self):
        flow = self.setup_flow("job", "send")
        candidate = self.gmail.thread["messages"][0]
        for label in ("SENT", "DRAFT"):
            self.assertFalse(inspect_message({"messages": [candidate, {"labelIds": [label]}]}, TARGET, MAILBOX)["eligible"])
        mismatch = message("job", [("Reply-To", "unknown@other.example")])
        self.assertFalse(inspect_message({"messages": [mismatch]}, TARGET, MAILBOX)["eligible"])
        self.gmail.thread["messages"].append({"labelIds": ["SENT"]})
        flow.tick(100)
        self.assertFalse(any(path.endswith("/send") for path,_ in self.gmail.writes))

    def test_uncertain_send_is_never_replayed(self):
        flow = self.setup_flow("job", "send")
        directory = flow.root / "Reply"
        directory.mkdir(parents=True)
        (directory / "reply.txt").write_text("Fixture fixed template")
        (directory / "applied_ai.pdf").write_bytes(b"%PDF-1.7\nfixture")
        self.gmail.send_error = True
        flow.tick(100)
        self.assertEqual(flow.control()["unconfirmed"], 1)
        with closing(self.catalog.connect()) as db, db:
            db.execute("UPDATE triage_messages SET done=0")
        flow.tick(400)
        self.assertEqual(sum(path.endswith("/send") for path,_ in self.gmail.writes), 1)

    def test_rejected_oauth_and_expired_history_surface_user_action(self):
        flow = self.setup_flow("receipt")
        self.gmail.history_error = GmailError(401, "expired")
        flow.tick(100)
        self.assertEqual(flow.control()["status"], "Reconnect Gmail")
        self.gmail.history_error = GmailError(404, "old")
        flow.tick(400)
        self.assertIn("history expired", flow.control()["status"])
        self.gmail.history_error = None
        flow.control("triage_reset")
        flow.tick(500)
        self.assertEqual(flow.control()["status"], "Previewed 0 · 0 important")
        self.assertEqual(self.gmail.writes, [])

    def test_inbox_search_passes_operators_and_keeps_newest_match_per_thread(self):
        class Mailbox:
            def api(self, path, params=None):
                if path == "/profile":
                    return {"emailAddress": MAILBOX}
                if path == "/messages":
                    self.query = params
                    return {"messages": [{"id": TARGET, "threadId": THREAD},
                                         {"id": "a000000000000002", "threadId": THREAD}]}
                if path == "/messages/" + TARGET:
                    return {"payload": {"headers": [{"name": "Subject", "value": "Newest result"}]}}
                raise AssertionError(path)
        gmail = Mailbox()
        result = search_mail(gmail, self.root / "not-needed", "subject:invoice is:unread", inbox=True)
        self.assertEqual(gmail.query["labelIds"], ["INBOX"])
        self.assertEqual(gmail.query["q"], "subject:invoice is:unread")
        self.assertEqual([(row["id"],row["name"]) for row in result["rows"]],[(THREAD,"Newest result")])

    def test_disconnected_mail_falls_back_to_index_but_inbox_requires_gmail(self):
        class Disconnected:
            def api(self, *_):
                raise GmailError(401, "No consent")
        source = self.root / "mail.sqlite"
        with closing(sqlite3.connect(source)) as db, db:
            db.executescript("CREATE TABLE documents(source TEXT); CREATE TABLE chunks(source,text,metadata);")
            key = f"gmail:{MAILBOX}:{TARGET}"
            db.execute("INSERT INTO documents VALUES(?)", (key,))
            db.execute("INSERT INTO chunks VALUES(?,?,?)",
                       (key,"From: Fixture\nSubject: Sample invoice\n\nExample.",'{"offset":0}'))
        remote = Disconnected()
        indexed = search_mail(remote, source, "invoice")
        self.assertEqual(indexed["rows"][0]["path"],"Indexed mail")
        self.assertEqual(indexed["rows"][0]["account"],MAILBOX)
        inbox = search_mail(remote, source, "invoice", inbox=True)
        self.assertEqual(inbox["rows"][0]["id"],"workflows")
