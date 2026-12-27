"""Mac-only, local text and screenshot comparison using existing weights and synthetic inputs."""

import argparse
import base64
import json
import os
from pathlib import Path
import socket
import subprocess
import tempfile
import time
from urllib.request import Request, urlopen
from PIL import Image, ImageDraw, ImageFont

MODEL = "mlx-community/Qwen3.5-9B-4bit"


def http_case(base, model, key, text, picture):
    content = text
    if picture:
        url = "data:image/png;base64," + base64.b64encode(picture.read_bytes()).decode()
        content = [
            {"type": "text", "text": text},
            {"type": "image_url", "image_url": {"url": url}},
        ]
    body = {
        "model": model,
        "messages": [{"role": "user", "content": content}],
        "stream": True,
        "stream_options": {"include_usage": True},
        "temperature": 0,
        "max_tokens": 100,
        "chat_template_kwargs": {"enable_thinking": False},
        "reasoning_effort": "none",
    }
    headers = {"Content-Type": "application/json"}
    if key:
        headers["Authorization"] = "Bearer " + key
    start = time.monotonic()
    first = None
    output = ""
    tokens = None
    with urlopen(
        Request(
            base + "/chat/completions", data=json.dumps(body).encode(), headers=headers
        ),
        timeout=160,
    ) as response:
        for line in response:
            if not line.startswith(b"data:") or line[5:].strip() == b"[DONE]":
                continue
            item = json.loads(line[5:])
            if "error" in item:
                raise RuntimeError(
                    "Synthetic benchmark request failed: " + str(item["error"])[:400]
                )
            tokens = (item.get("usage") or {}).get("completion_tokens", tokens)
            for choice in item.get("choices", []):
                delta = choice.get("delta", {}).get("content")
                if delta:
                    first = first or time.monotonic()
                    output += delta
    return output, tokens, first - start if first else None, time.monotonic() - start


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("runtime", choices=("mlx", "studio", "llama"))
    parser.add_argument(
        "--llama-server",
        type=Path,
        help="Alternate llama-server for an identical-weight comparison",
    )
    args = parser.parse_args()
    os.environ["HF_HUB_OFFLINE"] = "1"
    home = Path.home()
    start = time.monotonic()
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        image = root / "fixture.png"
        im = Image.new("RGB", (660, 155), "#17191c")
        draw = ImageDraw.Draw(im)
        font = ImageFont.truetype("/System/Library/Fonts/Menlo.ttc", 39)
        draw.text((30, 42), "build tag: LIME-742", font=font, fill="#eef1f4")
        im.save(image)
        runner = None
        try:
            if args.runtime == "mlx":
                from huggingface_hub import snapshot_download
                from mlx_vlm import load, stream_generate
                from mlx_vlm.prompt_utils import apply_chat_template

                local = snapshot_download(MODEL, local_files_only=True)
                network, processor = load(local)

                def run(text, pic):
                    begin = time.monotonic()
                    prompt = apply_chat_template(
                        processor,
                        network.config,
                        text,
                        num_images=int(bool(pic)),
                        enable_thinking=False,
                    )
                    first = None
                    output = ""
                    tokens = 0
                    for chunk in stream_generate(
                        network,
                        processor,
                        prompt,
                        image=[str(pic)] if pic else None,
                        temperature=0,
                        max_tokens=100,
                    ):
                        if chunk.text:
                            first = first or time.monotonic()
                            output += chunk.text
                        tokens = chunk.generation_tokens
                    return (
                        output,
                        tokens,
                        first - begin if first else None,
                        time.monotonic() - begin,
                    )
            elif args.runtime == "studio":
                from setup_studio import warm

                key = warm(MODEL)

                def run(text, pic):
                    return http_case("http://127.0.0.1:8888/v1", MODEL, key, text, pic)
            else:
                from huggingface_hub import hf_hub_download
                recipe = json.loads((Path(__file__).parent / "recipes/local-gguf.json").read_bytes())
                weights = {role: hf_hub_download(recipe["repo"], recipe[role]["file"],
                               revision=recipe["revision"], local_files_only=True)
                           for role in ("model", "projector")}
                with socket.socket() as s:
                    s.bind(("127.0.0.1", 0))
                    port = s.getsockname()[1]
                log = (root / "server.log").open("w+")
                server = (
                    args.llama_server
                    or home / ".unsloth/llama.cpp/build/bin/llama-server"
                )
                runner = subprocess.Popen(
                    [
                        server,
                        "-m",
                        weights["model"],
                        "--mmproj",
                        weights["projector"],
                        "--host",
                        "127.0.0.1",
                        "--port",
                        str(port),
                        "--alias",
                        "local-4b",
                        "-c",
                        "4096",
                        "-np",
                        "1",
                        "-ngl",
                        "99",
                        "--reasoning-budget",
                        "0",
                    ],
                    stdout=log,
                    stderr=log,
                )
                base = f"http://127.0.0.1:{port}"
                for _ in range(300):
                    if runner.poll() is not None:
                        log.seek(0)
                        raise RuntimeError(log.read()[-1500:])
                    try:
                        with urlopen(base + "/health", timeout=0.5) as r:
                            if r.status == 200:
                                break
                    except OSError:
                        time.sleep(0.2)

                def run(text, pic):
                    return http_case(base + "/v1", "local-4b", None, text, pic)

            print(
                json.dumps(
                    {
                        "runtime": args.runtime,
                        "ready_seconds": round(time.monotonic() - start, 3),
                    }
                ),
                flush=True,
            )
            for name, text, pic, expected in [
                (
                    "code",
                    "Return only the number printed by this Python code: print(sum(x*x for x in range(5)))",
                    None,
                    "30",
                ),
                (
                    "vision",
                    "Read the build tag in the image. Reply with only the tag.",
                    image,
                    "LIME-742",
                ),
                *[
                    (
                        f"sequence-{i}",
                        f"Print the integers from {i} through {i + 23}, in order, separated by spaces. No other text.",
                        None,
                        " ".join(str(n) for n in range(i, i + 24)),
                    )
                    for i in range(1, 4)
                ],
            ]:
                answer, tokens, first, total = run(text, pic)
                print(
                    json.dumps(
                        {
                            "case": name,
                            "exact": " ".join(answer.split()) == expected,
                            "output": answer[:160],
                            "tokens": tokens,
                            "first_s": round(first, 3) if first is not None else None,
                            "total_s": round(total, 3),
                            "visible_decode_tps": round(
                                (tokens - 1) / (total - first), 1
                            )
                            if tokens and first and total > first
                            else None,
                        }
                    ),
                    flush=True,
                )
        finally:
            if runner is not None:
                runner.terminate()
                try:
                    runner.wait(timeout=8)
                except subprocess.TimeoutExpired:
                    runner.kill()
                    runner.wait()


if __name__ == "__main__":
    main()
