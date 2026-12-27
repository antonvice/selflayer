"""Offline tests of the Selfie Live bridge to Reality Check and Studio."""
import base64
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import live_article as article


class ArticleTests(unittest.TestCase):
    url = "https://news.example/story"
    job = {"id": "a"*32, "status": "queued"}
    result = dict(job, status="complete", summary="1 supported", report_url="/r/"+"b"*32)
    html = """<h1 id="article-title">Memory &amp; sleep</h1>
        <details class="claim" data-verdict="supported"><strong>Sleep helps recall.</strong>
        <figure class="evidence"><a href="https://study.example/paper#:~:text=abc">Study</a>
        <a href="http://localhost/private">Ignore</a></figure></details>"""

    @patch.object(article, "ready")
    @patch.object(article.time, "sleep")
    def test_local_report_and_public_draft(self, *_):
        with patch.object(article, "request", side_effect=[self.job, self.result, self.html]) as req:
            report = article.verify(self.url + "?utm_source=reader#top")
        req.assert_any_call("/api/audits", {"url": self.url, "local_only": True})
        self.assertEqual(report["title"], "Memory & sleep")
        self.assertEqual(report["evidence"], ["https://study.example/paper"])
        self.assertEqual(report["report"], article.ORIGIN+self.result["report_url"])
        with patch.object(article, "complete", return_value={"choices":[{"message":{
            "content":"Check this out http://localhost/private"}}]}):
            output = article.draft(report)
        self.assertEqual(output["writer"], "Local template")
        self.assertIn("Sleep helps recall.", output["draft"])
        self.assertIn(report["evidence"][0], output["draft"])
        self.assertNotIn(article.ORIGIN, output["draft"])
        self.assertNotIn("localhost", output["draft"])

    @patch.object(article, "ready")
    @patch.object(article.time, "sleep")
    def test_reject_wrong_job_and_report_redirect(self, *_):
        for bad in [dict(self.result, id="c"*32), dict(self.result, report_url=self.url)]:
            with patch.object(article, "request", side_effect=[self.job, bad]), self.assertRaises(ValueError):
                article.verify(self.url)

    @patch.object(article, "ready")
    def test_refuse_private_inputs_before_start(self, start):
        for url in ("file:///x", "http://127.0.0.1", "http://my.mac.local", "https://me@news.example",
                    self.url+"?key=x", "chrome://settings", "https://example.com:9999"):
            with self.assertRaises(ValueError):
                article.verify(url)
        start.assert_not_called()

    def test_no_image_model_load(self):
        with patch.object(article.studio, "request", return_value={"loaded": False}) as call:
            self.assertEqual(article.illustrate("Sleep"), {})
        call.assert_called_once_with("/api/inference/images/status", owner=True, timeout=4)

    def test_loaded_image_response(self):
        data = base64.b64encode(b"\x89PNG\r\n\x1a\n").decode()
        with patch.object(article.studio, "request", side_effect=[
                {"loaded": True, "repo_id": "fixture"}, {"data":[{"b64_json": data}]}]) as call:
            self.assertEqual(article.illustrate("Sleep"), {"image":data})
        self.assertEqual(call.call_args.args[1]["model"], "fixture")


if __name__ == "__main__":
    unittest.main()
