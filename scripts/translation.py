"""Punk Bar offline EN ↔ RU. Run with --install once to prepare the private runtime."""
import json
from pathlib import Path
import re
import select
import subprocess
import sys
import threading

HOME = Path.home() / "Library/Application Support/Selflayer/Translation"
PYTHON = HOME / "venv/bin/python"
PACKS = {
    "en_ru": "591d743ae103752b88ffc38785c50421320f4eff93c8967e0d3d2e14d4e27811",
    "ru_en": "e9ba8bf722d10a4a4c39f74289d5938fd47eac08dbe4ed0afd22d89445a5c3ac",
}
IDLE_SECONDS = 45
_process = None


def install(downloads=None):
    import hashlib
    import os
    import tempfile
    import zipfile

    os.umask(0o077)
    HOME.mkdir(parents=True, exist_ok=True)
    if not PYTHON.exists():
        subprocess.run(["uv", "venv", "--python", "3.12", PYTHON.parents[1]], check=True)
    subprocess.run(["uv", "pip", "install", "--python", PYTHON, "--only-binary=:all:",
                    "ctranslate2==4.9.4", "sentencepiece==0.2.3"], check=True)
    for pair, expected in PACKS.items():
        target = HOME / pair
        if target.exists():
            continue
        name = f"translate-{pair}-1_9"
        with tempfile.TemporaryDirectory(dir=HOME) as tmp:
            package = Path(tmp) / "download"
            if downloads:
                package = Path(downloads) / (pair + ".argosmodel")
            else:
                subprocess.run(["curl", "-fsS", "--retry", "2", "--max-time", "600",
                                f"https://argos-net.com/v1/{name}.argosmodel", "-o", package], check=True)
            with package.open("rb") as file:
                if hashlib.file_digest(file, "sha256").hexdigest() != expected:
                    raise ValueError(f"Unexpected checksum for {name}")
            with zipfile.ZipFile(package) as archive:
                for asset in ("sentencepiece.model", "model/model.bin", "model/config.json", "model/shared_vocabulary.json", "README.md", "metadata.json"):
                    archive.extract(name + "/" + asset, tmp)
            (Path(tmp) / name).rename(target)


def direction(text):
    if not isinstance(text, str) or len(text) > 500:
        raise ValueError("Translate up to 500 characters at a time.")
    ru = len(re.findall("[а-яё]", text, re.I))
    en = len(re.findall("[a-z]", text, re.I))
    if not ru and not en:
        raise ValueError("Type English or Russian after tr:")
    return "ru_en" if ru >= en else "en_ru"


def translate(text):
    # Called serially by the launcher's translation queue. No text in argv or logs.
    global _process
    pair = direction(text)
    if not PYTHON.is_file() or not (HOME / pair / "model/model.bin").is_file():
        raise ValueError("Offline translation needs setup. Run python3 scripts/translation.py --install.")
    for attempt in range(2):
        if _process is None or _process.poll() is not None:
            _process = subprocess.Popen([PYTHON, "-I", "-B", "-u", __file__, "--worker"],
                                        stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True, encoding="utf-8")
            threading.Thread(target=_process.wait, daemon=True).start()
        try:
            _process.stdin.write(json.dumps([pair, text]) + "\n")
            _process.stdin.flush()
            if not select.select([_process.stdout], [], [], 15)[0]:
                _process.kill()
                _process.wait()
                raise ValueError("Translation timed out. Try a shorter phrase.")
            line = _process.stdout.readline()
            if line:
                result = json.loads(line)
                if "error" in result:
                    raise ValueError(result["error"])
                return result
        except BrokenPipeError:
            pass
        _process = None  # The worker may have reached its idle deadline as we wrote.
    raise ValueError("Couldn’t start the offline translator.")


def worker():
    import ctranslate2
    import sentencepiece

    current = None
    model = None
    while select.select([sys.stdin], [], [], IDLE_SECONDS)[0]:
        line = sys.stdin.readline()
        if not line:
            break
        pair, text = json.loads(line)
        if pair != current:
            model = None
            root = HOME / pair
            tokenizer = sentencepiece.SentencePieceProcessor(model_file=str(root / "sentencepiece.model"))
            model = ctranslate2.Translator(str(root / "model"), device="cpu", compute_type="int8", intra_threads=3)
            current = pair
        tokens = tokenizer.encode(text.strip(), out_type=str)
        if len(tokens) > 256:
            print(json.dumps({"error": "Try a shorter phrase."}), flush=True)
            continue
        response = model.translate_batch([tokens], beam_size=4, num_hypotheses=3,
                                         max_input_length=256, max_decoding_length=512)[0]
        results, seen = [], set()
        for hypothesis in response.hypotheses:
            value = tokenizer.decode(hypothesis).strip()
            key = value.casefold().rstrip(" .!?")
            if key and key not in seen:
                results.append(value)
                seen.add(key)
        output = {"direction": pair.upper().replace("_", " → "), "results": results}
        print(json.dumps(output if results else {"error": "No translation found."}), flush=True)


if __name__ == "__main__":
    if sys.argv[1:2] == ["--install"]:
        install(*sys.argv[2:])
    elif sys.argv[1:] == ["--worker"]:
        worker()
