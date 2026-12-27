"""Compare both installed macOS speech runtimes with identical, paced synthetic PCM."""

import argparse
from contextlib import ExitStack
import http.client
import json
from pathlib import Path
import socket
import subprocess
import tempfile
from threading import Thread
import time
import wave


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("studio_gguf", type=Path)
    parser.add_argument("metadata", type=Path)
    args = parser.parse_args()
    home = Path.home()
    audio_bin = home / ".unsloth/audio.cpp/audiocpp_server"
    runner = Path("/Applications/Selflayer.app/Contents/MacOS/whisperpunk-nemotron")
    handy = (
        home
        / "Library/Application Support/com.antonvice.murmur/models/nemotron-3.5-asr-streaming-0.6b-Q8_0.gguf"
    )
    with tempfile.TemporaryDirectory() as temporary, ExitStack() as stack:
        root = Path(temporary)
        model = root / args.studio_gguf.name
        model.symlink_to(args.studio_gguf.resolve(strict=True))
        for name in ("config.json", "processor_config.json", "tokenizer.json"):
            (root / name).symlink_to((args.metadata / name).resolve(strict=True))
        with socket.socket() as reservation:
            reservation.bind(("127.0.0.1", 0))
            port = reservation.getsockname()[1]
        config = root / "server.json"
        config.write_text(
            json.dumps(
                {
                    "host": "127.0.0.1",
                    "port": port,
                    "backend": "metal",
                    "lazy_load": False,
                    "models": [
                        {
                            "id": "speech",
                            "family": "nemotron_asr",
                            "path": str(model),
                            "task": "asr",
                            "mode": "streaming",
                        }
                    ],
                }
            )
        )
        log = stack.enter_context((root / "studio.log").open("w+"))
        studio = subprocess.Popen(
            [audio_bin, "--config", config, "--no-ui"], stdout=log, stderr=log
        )

        def terminate(process):
            if process.poll() is None:
                process.kill()
            process.wait()

        stack.callback(terminate, studio)
        for _ in range(300):
            if studio.poll() is not None:
                log.seek(0)
                raise RuntimeError(log.read()[-1200:])
            try:
                connection = http.client.HTTPConnection("127.0.0.1", port, timeout=1)
                connection.request("GET", "/health")
                if connection.getresponse().status == 200:
                    break
            except OSError:
                time.sleep(0.1)
            finally:
                connection.close()
        native = subprocess.Popen(
            [runner, handy],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            text=True,
        )
        stack.callback(terminate, native)

        def call(**body):
            native.stdin.write(json.dumps(body) + "\n")
            native.stdin.flush()
            res = json.loads(native.stdout.readline())
            if "error" in res:
                raise RuntimeError(res["error"])
            return res

        call(op="reset")
        for voice, phrase in (
            (
                "Samantha",
                "First words matter. Find the copper key and open the blue door.",
            ),
            ("Milena", "Первые слова важны. Найди медный ключ и открой синюю дверь."),
        ):
            sample = root / "sample.wav"
            subprocess.run(
                [
                    "say",
                    "-v",
                    voice,
                    "-o",
                    str(sample),
                    "--file-format=WAVE",
                    "--data-format=LEI16@16000",
                    phrase,
                ],
                check=True,
            )
            with wave.open(str(sample)) as wav:
                assert (
                    wav.getsampwidth() == 2
                    and wav.getnchannels() == 1
                    and wav.getframerate() == 16000
                )
                pcm = wav.readframes(wav.getnframes())
            chunks = [pcm[i : i + 15360] for i in range(0, len(pcm), 15360)]

            def pace():
                start = time.monotonic()
                end = start
                for chunk in chunks:
                    end += len(chunk) / 32000
                    time.sleep(max(0, end - time.monotonic()))
                    yield chunk

            begin = time.monotonic()
            call(op="begin", language="en_ru")
            first = None
            for chunk in pace():
                part = root / "chunk.wav"
                with wave.open(str(part), "wb") as out:
                    out.setparams((1, 2, 16000, 0, "NONE", "not compressed"))
                    out.writeframes(chunk)
                result = call(op="feed", path=str(part))
                if result.get("text") and first is None:
                    first = time.monotonic() - begin
            release = time.monotonic()
            result = call(op="finish")
            print(
                json.dumps(
                    dict(
                        engine="Selflayer",
                        voice=voice,
                        first=first,
                        release=time.monotonic() - release,
                        text=result.get("text"),
                    ),
                    ensure_ascii=False,
                ),
                flush=True,
            )
            conn = http.client.HTTPConnection("127.0.0.1", port, timeout=60)
            conn.putrequest(
                "POST",
                "/v1/audio/transcriptions/live?model=speech&sample_rate=16000&channels=1&sample_format=s16le",
            )
            conn.putheader("Transfer-Encoding", "chunked")
            conn.putheader("Content-Type", "application/octet-stream")
            conn.endheaders()
            writer = conn.sock.dup()
            times = {}

            def upload():
                try:
                    for chunk in pace():
                        writer.sendall(f"{len(chunk):x}\r\n".encode() + chunk + b"\r\n")
                    times["release"] = time.monotonic()
                    writer.sendall(b"0\r\n\r\n")
                except OSError:
                    pass
                finally:
                    writer.close()

            begin = time.monotonic()
            thread = Thread(target=upload)
            thread.start()
            try:
                response = conn.getresponse()
                if response.status != 200:
                    print(
                        "Studio live",
                        response.status,
                        response.read(900).decode(),
                        flush=True,
                    )
                    continue
                partials = []
                for line in response:
                    if not line.startswith(b"data:") or line[5:].strip() == b"[DONE]":
                        continue
                    event = json.loads(line[5:])
                    if "error" in event or event.get("type") == "error":
                        print("Studio error", str(event)[:700], flush=True)
                    value = event.get("delta") or event.get("text")
                    if value:
                        times.setdefault("first", time.monotonic())
                        partials.append((event.get("type"), value))
                done = time.monotonic()
                print(
                    json.dumps(
                        dict(
                            engine="Studio",
                            voice=voice,
                            first=times["first"] - begin if "first" in times else None,
                            release=done - times.get("release", done),
                            events=partials,
                        ),
                        ensure_ascii=False,
                    ),
                    flush=True,
                )
            finally:
                thread.join(65)
                conn.close()


if __name__ == "__main__":
    main()
