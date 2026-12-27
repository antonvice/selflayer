"""Optional offscreen test of two turns through the shared local vision checkpoint."""
import base64
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]


@unittest.skipUnless(os.getenv("WHISPERPUNK_TEST_MLX") == "1", "requires the installed MLX vision snapshot")
class LocalVision(unittest.TestCase):
    def test_screenshot_reused_on_followup_with_one_model_load(self):
        from PIL import Image, ImageDraw, ImageFont
        picture = base64.b64encode((ROOT / "scripts/fixtures/history-two-codes.png").read_bytes()).decode()
        messages = [{"role": "user", "content": "Return only the build tag from the screenshot.",
                     "image": "data:image/png;base64," + picture}]
        worker = subprocess.Popen([sys.executable, "-IB", str(ROOT / "scripts/unsloth_worker.py")],
                                  text=True, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                  env={**os.environ, "HF_HUB_OFFLINE": "1"})
        try:
            loads = 0
            for job, expected in enumerate(("LIME-742", "VIOLET-319", "ICE-401"), 1):
                if job == 3:
                    # Same input shape and question, different pixels. A stale cache would answer LIME-742.
                    with Image.open(ROOT / "scripts/fixtures/history-two-codes.png") as original:
                        other = Image.new("RGB", original.size, color="white")
                    ImageDraw.Draw(other).text((28,38),"build tag: ICE-401",fill="black",
                                              font=ImageFont.truetype("/System/Library/Fonts/Menlo.ttc",32))
                    buf=io.BytesIO()
                    other.save(buf, format="PNG")
                    messages=[{"role":"user","content":"Return only the build tag from the screenshot.",
                               "image":"data:image/png;base64,"+base64.b64encode(buf.getvalue()).decode()}]
                worker.stdin.write(json.dumps({"id": str(job), "system": "Read codes exactly. Return only the requested code.",
                                               "messages": messages, "max_tokens": 32}) + "\n")
                worker.stdin.flush()
                deltas = []
                for line in worker.stdout:
                    row = json.loads(line)
                    self.assertEqual(row["id"], str(job))
                    self.assertNotEqual(row["type"], "error", row)
                    if row["type"] == "status":
                        loads += int(row["phase"] == "loading")
                    if row["type"] == "delta":
                        deltas.append(row["text"])
                    if row["type"] == "done":
                        self.assertEqual(row["load_count"], 1)
                        self.assertFalse(row["stopped"])
                        self.assertEqual(row["stats"]["image_cache_hits"], int(job >= 2))
                        break
                self.assertEqual("".join(deltas).strip(), expected)
                messages.extend([{"role": "assistant", "content": expected},
                                 {"role": "user", "content": "Return only the backup code from the earlier screenshot."}])
            self.assertEqual(loads, 1)
        finally:
            worker.stdin.close()
            try:
                worker.wait(10)
            except subprocess.TimeoutExpired:
                worker.kill()
                worker.wait()
            worker.stdout.close()
