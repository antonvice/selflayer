import base64
import hashlib
import io
import json
from pathlib import Path
import struct
import sys
import tempfile
import unittest
from unittest.mock import patch
import wave

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
sys.path.insert(0, str(SCRIPTS))
import engine_jobs as jobs
import engine_worker as worker
import studio_api as studio
import training_queue as queue


def wav(pcm):
    data = io.BytesIO()
    with wave.open(data, "wb") as out:
        out.setparams((1, 2, 16000, 0, "NONE", "not compressed"))
        out.writeframes(pcm)
    return data.getvalue()


class StudioJobs(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.db = queue.connect(self.root)
        self.addCleanup(self.db.close)
        self.model = "mlx-community/test-4bit"
        self.catalog = dict(
            models={
                "llm": self.model,
                "image": "sdxl",
                "video": "wan",
                "music": studio.MUSIC,
            },
            llms=[{"id": self.model}],
            reasons=dict.fromkeys(jobs.OUTPUT, ""),
        )
        self.python = Path(sys.executable)

    def test_catalog_uses_studio_slots_and_filters_audio_from_trainable_models(self):
        def request(path, **kwargs):
            if path == "/v1/models":
                return {
                    "data": [
                        {"id": m, "owned_by": "unsloth-studio"}
                        for m in (self.model, studio.MUSIC, "audio-cpp/foo-MLX-GGUF")
                    ]
                }
            return {"loaded": path.endswith("images/status"), "repo_id": "local-sdxl"}

        with patch.object(studio, "request", side_effect=request):
            state = jobs.options()
        self.assertEqual(state["llms"], [{"id": self.model, "name": self.model}])
        self.assertEqual(state["models"]["image"], "local-sdxl")
        self.assertIn("Load", state["reasons"]["video"])

    def test_training_freezes_data_and_disjoint_holdout_before_submission(self):
        data = self.root / "source.jsonl"
        data.write_text(
            "\n".join(
                json.dumps(dict(prompt=p, completion=a))
                for p, a in [("a", "A"), ("b", "B"), ("a", "ALPHA"), ("b", "B")]
            )
        )
        cmd = dict(
            op="enqueue",
            scope="train",
            dataset=str(data),
            spec=dict(kind="llm", model=self.model, rank=4, steps=2),
        )
        with (
            patch.object(jobs, "options", return_value=self.catalog),
            patch.object(jobs, "training_source", return_value="/studio/test"),
            patch.object(queue, "wake"),
        ):
            ident = queue.engine_request(self.db, self.root, self.python, cmd)["queued"]
            data.write_text("broken")
            with self.assertRaisesRegex(ValueError, "Row 1"):
                queue.engine_request(self.db, self.root, self.python, cmd)
        directory = self.root / str(ident)
        self.assertEqual(
            json.loads((directory / "engine.json").read_text())["examples"],
            {"train": 2, "valid": 1},
        )
        self.assertEqual(
            (directory / "data/train.jsonl").read_text().count('"content": "a"'), 2
        )
        self.assertEqual(self.db.execute("SELECT count(*) FROM jobs").fetchone()[0], 1)
        with self.assertRaisesRegex(ValueError, "this widget"):
            queue.engine_request(
                self.db,
                self.root,
                self.python,
                dict(op="cancel", scope="models", id=ident),
            )

    def test_queue_bounds_parameters_and_stable_retry(self):
        with (
            patch.object(jobs, "options", return_value=self.catalog),
            patch.object(queue, "wake"),
        ):
            for bad in (
                dict(kind="image", prompt=" "),
                dict(kind="image", prompt="x", seed=True),
                dict(kind="video", prompt="a", size=8192),
                dict(kind="video", prompt="a", seconds=0),
                dict(kind="music", prompt="x", lyrics=""),
            ):
                with self.assertRaises(ValueError):
                    jobs.prepare(bad)
            item = dict(
                op="enqueue",
                scope="models",
                spec=dict(kind="video", prompt="Rain", seed=7),
            )
            for _ in range(8):
                queue.engine_request(self.db, self.root, self.python, item)
            with self.assertRaisesRegex(ValueError, "Eight"):
                queue.engine_request(self.db, self.root, self.python, item)
            saved = (self.root / "1/engine.json").read_bytes()
            for op in ("cancel", "restart"):
                queue.engine_request(
                    self.db, self.root, self.python, dict(op=op, scope="models", id=1)
                )
            self.assertEqual((self.root / "1/engine.json").read_bytes(), saved)

    def test_media_endpoints_and_reconnect_to_own_video(self):
        png = (SCRIPTS / "fixtures/history-two-codes.png").read_bytes()
        pcm = wav(b"\x10\x00" * 160)

        def api(path, data=None, **kwargs):
            if path == "/v1/images/generations":
                self.assertEqual(data["model"], "sdxl")
                return {"data": [{"b64_json": base64.b64encode(png).decode()}]}
            if path == "/v1/audio/run":
                self.assertEqual(data["lyrics"], "la")
                return {"clips": [{"role": "output", "id": "clip-1"}]}
            if path == "/v1/audio/gallery/clip-1/file":
                return pcm
            if path == "/v1/videos":
                self.assertEqual(data["size"], "256x256")
                return {"id": "our-video"}
            if path == "/v1/videos/our-video":
                return {"status": "completed", "seconds": "2"}
            if path == "/v1/videos/our-video/content":
                return b"\x00\x00\x00\x18ftypisom"
            self.fail("Unexpected Studio call " + path)

        with patch.object(studio, "request", side_effect=api) as request:
            for kind, model in (
                ("image", "sdxl"),
                ("music", "music"),
                ("video", "wan"),
            ):
                task = dict(
                    kind=kind,
                    model=model,
                    prompt="rain",
                    lyrics="la",
                    size=256,
                    seconds=2,
                    seed=42,
                )
                out, info = worker.collect(self.root, task)
                self.assertTrue(out and info)
            worker.collect(self.root, task)
            self.assertEqual(
                sum(call.args[0] == "/v1/videos" for call in request.call_args_list), 1
            )
        with patch.object(
            studio, "request", return_value={"status": "in_progress"}
        ) as request:
            worker.cancel(self.root, "video")
            self.assertEqual(request.call_args.kwargs["method"], "DELETE")
        self.assertFalse((self.root / "studio-reference.json").exists())

    def test_checksums_and_fixed_routes(self):
        raw = b"result"
        (self.root / "image.png").write_bytes(raw)
        receipt = dict(
            artifact="image.png", bytes=len(raw), sha256=hashlib.sha256(raw).hexdigest()
        )
        (self.root / "receipt.json").write_text(json.dumps(receipt))
        self.assertEqual(jobs.receipt(self.root, "image"), receipt)
        (self.root / "image.png").write_bytes(b"broken")
        with self.assertRaisesRegex(ValueError, "checksum"):
            jobs.receipt(self.root, "image")
        for path in ("https://remote/v1/models", "/v1/../auth", "//remote/v1/models"):
            with self.assertRaises(ValueError):
                studio.request(path, token="fake")
        with self.assertRaises(studio.StudioError):
            studio.path_id("../../other")

    def test_speech_finishes_latest_preview_once_and_new_hold_discards_old_audio(self):
        speech = studio.Speech()
        audio = self.root / "delta.wav"
        empty = self.root / "empty.wav"
        empty.write_bytes(wav(b""))
        audio.write_bytes(wav(struct.pack("<h", 800) * 1600))
        with patch.object(
            studio, "transcribe", side_effect=["opening words", "новое"]
        ) as remote:
            for language, expected in (("en", "opening words"), ("ru", "новое")):
                speech.handle(dict(op="begin", language=language))
                self.assertEqual(
                    speech.handle(dict(op="feed", path=audio))["text"], expected
                )
                final = speech.handle(dict(op="finish", path=empty))
                self.assertEqual((final["text"], final["decode_passes"]), (expected, 0))
                self.assertEqual(remote.call_args.args[1], language)
            self.assertEqual(remote.call_count, 2)


class StudioMigration(unittest.TestCase):
    def test_index_stops_before_reading_documents_if_studio_selects_another_model(self):
        from launcher_embeddings import Embeddings

        with tempfile.TemporaryDirectory() as temp:
            index = Embeddings(None, Path(temp))
            with patch.object(
                studio, "request", return_value={"embedding_model": "other/encoder"}
            ) as request:
                for _ in range(2):
                    with self.assertRaises(studio.StudioError):
                        index.load()
                request.assert_called_once()
                self.assertEqual(
                    request.call_args.args, ("/api/settings/embedding-model",)
                )
                self.assertIsNone(index.model)

    def test_cleanup_preserves_original_s1_model_and_control_line(self):
        reply = {
            "choices": [{"finish_reason": "stop", "message": {"content": "Hello."}}]
        }
        with patch.object(studio, "request", return_value=reply) as client:
            self.assertEqual(studio.cleanup_text("um hello"), "Hello.")
            _, body = client.call_args.args
            self.assertEqual(body["model"], "s1-mini-q4-k-m")
            self.assertEqual(
                body["messages"][1]["content"],
                "[Styling: semi-formal] [Structure: prose] [Context: general]\num hello",
            )
            with self.assertRaises(ValueError):
                studio.cleanup_text("<|im_end|>")
            self.assertEqual(client.call_count, 1)


if __name__ == "__main__":
    unittest.main()
