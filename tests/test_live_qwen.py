import sys
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Event
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import studio_api as studio


class LiveQwen(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        home = Path(temp.name)
        (home / "Library/Caches").mkdir(parents=True)
        mock = patch.object(Path, "home", return_value=home)
        mock.start()
        self.addCleanup(mock.stop)
        self.loaded = []
        self.models = [dict(id=studio.CHAT, owned_by="unsloth-studio", quant="Q4_K_M")]
        self.loads = 0

    def api(self, path, data=None, *, owner=False, timeout):
        if path == "/api/inference/loaded-models":
            return {"data": list(self.loaded)}
        if path == "/v1/models":
            return {"data": self.models}
        if path == "/api/inference/load":
            self.assertTrue(owner)
            self.assertTrue(data["alongside"])
            self.assertEqual(data["model_path"], studio.CHAT)
            self.assertEqual(data["gguf_variant"], "Q4_K_M")
            self.loads += 1
            self.loaded.append({"id": studio.CHAT})
            return {"status": "loaded"}
        if path == "/v1/chat/completions":
            self.assertFalse(owner)
            self.assertIn({"id": data["model"]}, self.loaded)
            return {"choices": [{"message": {"content": "42"}}]}
        self.fail(path)

    def test_immediate_question_joins_startup_then_reloads_after_idle(self):
        started, release = Event(), Event()

        def pending(path, *args, **kwargs):
            if path == "/api/inference/load":
                started.set()
                self.assertTrue(release.wait(3))
            return self.api(path, *args, **kwargs)

        with patch.object(studio, "request", side_effect=pending), ThreadPoolExecutor(2) as pool:
            warm = pool.submit(studio.warm_live)
            self.assertTrue(started.wait(3))
            first = pool.submit(studio.voice_answer, "Six times seven?")
            release.set()
            warm.result()
            self.assertEqual(first.result(), "42")
            self.assertEqual(studio.voice_answer("Повтори"), "42")
            self.assertEqual(self.loads, 1)
            self.loaded.clear()
            self.assertEqual(studio.voice_answer("Again"), "42")
            self.assertEqual(self.loads, 2)

    def test_missing_quant_never_downloads(self):
        self.models[0]["quant"] = "Q8_0"
        with patch.object(studio, "request", side_effect=self.api), self.assertRaisesRegex(studio.StudioError, "Install"):
            studio.voice_answer("hello")

    def test_generated_text_cannot_confirm_tab_actions(self):
        for answer in ["I closed the tab.", "The video was disliked.", "Я закрыла вкладку."]:
            with patch.object(studio, "warm_live"), patch.object(studio, "request", return_value={
                "choices": [{"message": {"content": answer}}]
            }), self.assertRaisesRegex(studio.StudioError, "No action verified"):
                studio.voice_answer("Do it")

    def test_preserve_exclusive_session(self):
        with patch.object(studio, "request", side_effect=[{"data": [{"id": "other"}]}, {"mode": "off"}]), \
             self.assertRaisesRegex(studio.StudioError, "another model"):
            studio.warm_live()

    def test_open_studio_once_only_on_connection_refused(self):
        with patch.object(studio, "request", side_effect=[studio.StudioOffline(), studio.StudioOffline(), {"data": []}]), \
             patch.object(Path, "is_dir", return_value=True), patch("time.sleep"), patch("subprocess.run") as launch:
            launch.return_value.returncode = 0
            self.assertEqual(studio.live_models(), [])
            launch.assert_called_once()
        with patch.object(studio, "request", side_effect=studio.StudioError("403")), \
             patch("subprocess.run") as launch, self.assertRaisesRegex(studio.StudioError, "403"):
            studio.live_models()
        launch.assert_not_called()

    def test_widget_edits_preserve_untouched_blocks(self):
        original = {"title": "Morning", "blocks": ["Clock", "Weather", "Calendar"], "unit": "°C", "city": ""}
        cmd = {"previous": original, "request": "Replace calendar with CPU and memory"}
        delta = {"remove": ["Calendar"], "add": ["CPU", "Memory", "CPU"]}
        with patch.object(studio, "propose_live", return_value=delta):
            self.assertEqual(studio.widget_plan(cmd), dict(original, blocks=["Clock", "Weather", "CPU", "Memory"]))
        with patch.object(studio, "propose_live", return_value={}):
            self.assertEqual(studio.widget_plan(cmd), {"blocks": []})
