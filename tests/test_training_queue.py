import fcntl
import importlib.util
import io
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

SCRIPT = Path(__file__).resolve().parents[1] / "scripts/training_queue.py"
spec = importlib.util.spec_from_file_location("training_queue", SCRIPT)
queue = importlib.util.module_from_spec(spec)
spec.loader.exec_module(queue)


class TrainingQueue(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.db = queue.connect(self.root)
        self.addCleanup(self.db.close)
        self.python = Path(sys.executable)
        mock = patch.object(queue.engine, "available", return_value=True)
        mock.start()
        self.addCleanup(mock.stop)

    def change(self, op, **args):
        return queue.change(self.db, self.root, {"op": op, **args}, self.python)

    def test_custom_recipe_validation_and_immutable_queued_versions(self):
        sample = {"id":"mail-tips","name":"Message intent",
                  "question":{"type":"choice","instructions":"Which kind of message is this?",
                              "criteria":{"ask":"A question","tell":"A statement"}},
                  "train":[["Where is the train?","ask"],["I arrived.","tell"]],
                  "test":[["Is it ready?","ask"],["All done.","tell"]]}
        with self.assertRaises(ValueError):
            self.change("import",data={**sample, "repo":"other/base"})
        with self.assertRaises(ValueError):
            self.change("import",data={**sample,"test":sample["train"]})
        with self.assertRaises(ValueError):
            self.change("import",data={**sample,"id":"../other"})
        with self.assertRaises(ValueError):
            self.change("import",data={**sample,"id":queue.engine.load_recipe()["id"]})
        self.change("import",data=sample)
        first = self.change("enqueue",recipe=sample["id"],steps=4,rank=2)
        self.change("import",data={**sample,"name":"Revised","train":[["Why?","ask"],["Thank you.","tell"]]})
        second = self.change("enqueue",recipe=sample["id"],steps=4,rank=2)
        previous=queue.engine.load_recipe(self.root/str(first)/"recipe.json")
        self.assertEqual(previous["train"],sample["train"])
        self.assertEqual(previous["name"],"Message intent")
        self.assertEqual(queue.engine.load_recipe(self.root/str(second)/"recipe.json")["name"],"Revised")
        self.assertEqual(self.db.execute("SELECT COUNT(*) FROM recipes").fetchone()[0],1)
        with self.assertRaisesRegex(ValueError,"saved recipe"):
            self.change("enqueue",recipe="does-not-exist",steps=4,rank=2)

    def test_queue_persists_config_validates_states_and_rolls_back(self):
        for steps, rank in ((0, 4), (65, 2), (True, 2), (2, 3)):
            with self.assertRaises(ValueError):
                self.change("enqueue", steps=steps, rank=rank)
        with self.assertRaises(ValueError):
            self.change("resume", id=99)
        job = self.change("enqueue", steps=8, rank=4)
        self.assertEqual((self.root / str(job) / "recipe.json").read_bytes(), queue.engine.RECIPE.read_bytes())
        with self.assertRaises(ValueError):
            self.change("select", id=job)
        self.change("cancel", id=job)
        self.change("resume", id=job)
        with self.db:
            self.db.execute("UPDATE jobs SET state='ready' WHERE id=?", (job,))
        self.change("select", id=job)
        with sqlite3.connect(self.root / "jobs.sqlite3") as other:
            self.assertEqual(other.execute("SELECT job FROM selection").fetchone(), (job,))
        self.change("select", id=None)
        self.assertIsNone(self.db.execute("SELECT job FROM selection").fetchone())
        with self.assertRaises(ValueError):
            self.change("cancel", id=job)

    def test_recovery_respects_live_owner_and_ignores_partial_checkpoints(self):
        job = self.change("enqueue", steps=8, rank=4)
        with self.db:
            self.db.execute("UPDATE jobs SET state='training' WHERE id=?", (job,))
        directory = self.root / str(job)
        for step in (4, 8, 12):
            part = directory / "checkpoints" / f"checkpoint-{step}"
            part.mkdir(parents=True)
            for name in ("trainable.safetensors", "optimizer_state.safetensors"):
                (part / name).touch()
            if step != 12:
                (part / "trainer_state.json").touch()
        self.assertEqual(queue.checkpoint(directory).name, "checkpoint-8")
        with (self.root / "runner.lock").open("a") as owner:
            fcntl.flock(owner, fcntl.LOCK_EX)
            queue.recover(self.db, self.root, self.python)
            self.assertEqual(self.db.execute("SELECT state FROM jobs").fetchone()[0], "training")
            with patch.object(queue.generation.studio,"decide",return_value={"choice":"ask","probabilities":{"ask":1}}) as studio:
                self.assertEqual(queue.predict(self.db,self.root,self.python,"a test")["intent"],"ask")
                studio.assert_called_once()
        queue.recover(self.db, self.root, self.python)
        self.assertEqual(self.db.execute("SELECT state FROM jobs").fetchone()[0], "interrupted")
        self.change("resume", id=job)

    def test_partial_output_is_not_committed_and_recipe_covers_each_intent(self):
        job = self.change("enqueue", steps=4, rank=2)
        stream = io.StringIO('WHISPERPUNK {"event":"step","step":')
        queue.read_events(self.db, job, stream)
        self.assertEqual(stream.tell(), 0)
        stream.seek(0, 2)
        stream.write("2}\n")
        stream.seek(0)
        queue.read_events(self.db, job, stream)
        self.assertEqual(self.db.execute("SELECT step FROM jobs").fetchone()[0], 2)
        recipe = queue.engine.load_recipe()
        recipe["test"].append(recipe["train"][0])
        path = self.root / "duplicate.json"
        path.write_text(json.dumps(recipe))
        with self.assertRaisesRegex(ValueError, "duplicate"):
            queue.engine.load_recipe(path)

    def test_dictation_yields_then_releases_and_stale_marker_expires(self):
        marker = self.root / "dictation.active"
        marker.touch()
        with patch.dict(os.environ, WHISPERPUNK_TRAIN_ACTIVITY=str(marker)):
            thread = threading.Thread(target=queue.engine.yield_to_dictation)
            thread.start()
            time.sleep(.05)
            self.assertTrue(thread.is_alive())
            marker.unlink()
            thread.join(2)
            self.assertFalse(thread.is_alive())
            marker.touch()
            old = time.time() - 190
            os.utime(marker, (old, old))
            self.assertFalse(queue.engine.dictation_busy(marker))

    def test_archived_native_job_cannot_start_an_inprocess_trainer(self):
        job=self.change("enqueue",steps=1,rank=2)
        with patch.object(queue.subprocess,"Popen",side_effect=AssertionError("unexpected local inference")):
            queue.work(self.db,self.root,self.python)
        state,error=self.db.execute("SELECT state,error FROM jobs WHERE id=?",(job,)).fetchone()
        self.assertEqual(state,"failed")
        self.assertIn("Studio",error)
