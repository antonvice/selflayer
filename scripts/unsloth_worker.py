"""Selflayer's persistent MLX vision worker. Only JSON protocol uses stdout."""
import base64
import contextlib
import io
import json
import queue
import sys
import threading
import time
from pathlib import Path

CHECKPOINT = json.loads((Path(__file__).resolve().parent / "recipes/local-vision.json").read_text())
MODEL, REVISION = CHECKPOINT["model"], CHECKPOINT["revision"]
protocol = sys.stdout
jobs = queue.Queue(maxsize=1)
cancelled = threading.Event()
active_id = None
cancelled_ids = set()


def send(value):
    protocol.write(json.dumps(value, ensure_ascii=False, default=str) + "\n")
    protocol.flush()


def read_requests():
    global active_id
    for line in sys.stdin:
        try:
            request = json.loads(line)
            if "cancel" in request:
                cancelled_ids.add(request["cancel"])
                if request["cancel"] == active_id:
                    cancelled.set()
            else:
                jobs.put_nowait(request)
        except (ValueError, queue.Full):
            send({"id": request.get("id") if isinstance(locals().get("request"), dict) else None,
                  "type": "error", "error": "Finish the current reply first"})
    cancelled.set()
    jobs.put(None)


def load_engine():
    from huggingface_hub import snapshot_download
    from mlx_vlm import load
    from mlx_vlm.vision_cache import VisionFeatureCache
    class ScreenshotCache(VisionFeatureCache):
        hits = 0

        def get(self, key):
            features = super().get(key)
            if features is not None:
                self.hits += 1
            return features

    path = snapshot_download(MODEL, revision=REVISION, local_files_only=True)
    model, processor = load(path, trust_remote_code=False)
    return model, processor, ScreenshotCache(max_size=1)


def prepare_messages(messages):
    from PIL import Image
    prepared, images = [], []
    if not isinstance(messages, list) or not messages or len(messages) > 24:
        raise ValueError("Conversation is too long")
    if sum(len(str(message.get("content", "")).encode()) for message in messages) > 18_000:
        raise ValueError("Conversation is too long")
    for message in messages:
        if message.get("role") not in ("user", "assistant"):
            raise ValueError("Invalid message role")
        content = str(message.get("content", ""))
        if message.get("image"):
            if message["role"] != "user" or len(images) >= 2:
                raise ValueError("Keep at most two recent screenshots")
            header, encoded = message["image"].split(",", 1)
            if header not in ("data:image/png;base64", "data:image/jpeg;base64") or len(encoded) > 8_000_000:
                raise ValueError("Invalid screenshot")
            image = Image.open(io.BytesIO(base64.b64decode(encoded, validate=True)))
            image.thumbnail((1024, 1024))
            images.append(image.convert("RGB"))
            content = [{"type": "image"}, {"type": "text", "text": content}]
        prepared.append({"role": message["role"], "content": content})
    return prepared, images


def generate(backend, messages, images, system, limit):
    import mlx.core as mx
    from mlx_vlm import stream_generate
    from mlx_vlm.utils import prepare_inputs, should_add_special_tokens
    from mlx_vlm.vision_cache import processed_image_key
    model, processor, cache = backend
    # Use the checkpoint's template directly. Each image marker stays on its original turn.
    turns = ([{"role": "system", "content": system}] if system else []) + messages
    prompt = processor.apply_chat_template(turns, tokenize=False, add_generation_prompt=True, enable_thinking=False)
    prepared = {}
    if images:
        prepared = dict(prepare_inputs(processor, images=images, prompts=prompt,
                            image_token_index=model.config.image_token_index,
                            add_special_tokens=should_add_special_tokens(model.config.model_type, processor)))
        pixels, grid = prepared["pixel_values"], prepared["image_grid_thw"]
        key = processed_image_key(pixels, image_grid_thw=grid)
        features = cache.get(key)
        if features is None:
            # Qwen3.5 exposes its projector as vision_tower and accepts cached_image_features.
            # The generic streamer's encode_images hook is absent on this pinned model.
            features, _ = model.vision_tower(pixels.astype(model.vision_tower.patch_embed.proj.weight.dtype), grid)
            mx.eval(features)
            cache.put(key, features)
        prepared["cached_image_features"] = features
        prepared["mask"] = prepared.pop("attention_mask", None)
    return stream_generate(model, processor, prompt, **prepared,
                           temperature=0.2, top_p=0.9, max_tokens=limit)


def main():
    global active_id
    backend = None
    load_count = 0
    threading.Thread(target=read_requests, daemon=True).start()
    while True:
        request = jobs.get()
        if request is None:
            return
        active_id = request.get("id")
        cancelled.clear()
        if active_id in cancelled_ids:
            cancelled.set()
        started = time.monotonic()
        try:
            with contextlib.redirect_stdout(sys.stderr):
                if backend is None:
                    send({"id": active_id, "type": "status", "phase": "loading"})
                    backend = load_engine()
                    load_count += 1
                if cancelled.is_set():
                    send({"id": active_id, "type": "done", "stopped": True,
                          "warm": True, "load_count": load_count, "stats": None})
                    continue
                messages, images = prepare_messages(request.get("messages"))
                send({"id": active_id, "type": "ready", "warm": True, "load_count": load_count,
                      "runtime": "Selflayer MLX", "model": MODEL})
                stream = generate(backend, messages, images, str(request.get("system", ""))[:24_000],
                                  max(1, min(2048, int(request.get("max_tokens", 2048)))))
                last = None
                try:
                    for chunk in stream:
                        if cancelled.is_set():
                            break
                        if chunk.text:
                            send({"id": active_id, "type": "delta", "text": chunk.text})
                        last = chunk
                finally:
                    stream.close()
                send({"id": active_id, "type": "done", "stopped": cancelled.is_set(),
                      "warm": True, "load_count": load_count,
                      "elapsed_ms": round((time.monotonic() - started) * 1000),
                      "stats": {"prompt_tokens": last.prompt_tokens, "generation_tokens": last.generation_tokens,
                                "image_cache_hits": backend[2].hits} if last else None})
        except Exception as error:
            # Model/input text is never included in error diagnostics.
            send({"id": active_id, "type": "error", "error": f"Local MLX inference failed ({type(error).__name__})"})
        finally:
            cancelled_ids.discard(active_id)
            active_id = None


if __name__ == "__main__":
    main()
