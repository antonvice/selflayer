"""Install Selflayer's optional Apple Silicon llama.cpp runner. Model weights stay in place."""
import argparse
import fcntl
import hashlib
import json
import os
from pathlib import Path
import platform
import re
import shutil
import subprocess
import tarfile
import tempfile
import urllib.request

VERSION = "llama-b12776"
DIGEST = "cb0c5c97a1a4ad50a0d64e228a67694de5c3a876d1ae0077b39e3c2381f3a039"
URL = "https://github.com/ggml-org/llama.cpp/releases/download/b12776/" + VERSION + "-bin-macos-arm64.tar.gz"
LIBRARY = re.compile(r"lib(?:llama(?:-common|-server-impl)?|mtmd|ggml(?:-base|-blas|-cpu|-metal|-rpc)?)(?:\.\d+)*\.dylib")
ROOT = Path.home() / "Library/Application Support/Whisperpunk/Engine"


def wanted(name):
    return name in {"llama-server", "LICENSE"} or bool(LIBRARY.fullmatch(name))


def install_weights():
    recipe = json.loads((Path(__file__).parent / "recipes/local-gguf.json").read_text())
    cache = Path(os.environ.get("HF_HUB_CACHE") or Path(os.environ.get("HF_HOME") or Path.home()/".cache/huggingface")/"hub")
    snapshot = cache / ("models--" + recipe["repo"].replace("/", "--")) / "snapshots" / recipe["revision"]
    candidates = [shutil.which("hf"), Path.home() / "Library/Application Support/com.antonvice.murmur/runtime/bin/hf",
                  ROOT / "venv/bin/hf", "/opt/homebrew/bin/hf", "/usr/local/bin/hf"]
    cli = next((p for p in candidates if p and os.access(p, os.X_OK)), None)
    for asset in (recipe["model"], recipe["projector"]):
        path = snapshot / asset["file"]
        if not path.is_file():
            if not cli:
                raise ValueError("Install the Hugging Face CLI or run Setup Models first.")
            subprocess.run([cli, "download", recipe["repo"], asset["file"], "--revision", recipe["revision"],
                            "--cache-dir", str(cache)], check=True, stdout=subprocess.DEVNULL)
        digest = hashlib.sha256()
        with path.open("rb") as source:
            for chunk in iter(lambda: source.read(1024 * 1024), b""):
                digest.update(chunk)
        if digest.hexdigest() != asset["sha256"]:
            raise ValueError("Checksum mismatch for " + asset["file"])


def verify_version(directory):
    proc = subprocess.run([directory / "llama-server", "--version"], capture_output=True, timeout=15)
    if proc.returncode or b"build 12776," not in (proc.stdout + proc.stderr):
        raise ValueError("The installed runner did not report its expected build.")


def stage(archive, directory):
    digest = hashlib.sha256()
    with archive.open("rb") as stream:
        for block in iter(lambda: stream.read(262144), b""):
            digest.update(block)
    if digest.hexdigest() != DIGEST:
        raise ValueError("The llama.cpp archive does not match the pinned release checksum.")
    directory.mkdir(mode=0o700)
    with tarfile.open(archive, "r:gz") as bundle:
        for member in bundle:
            parent, _, name = member.name.rpartition("/")
            if parent != VERSION or not wanted(name):
                continue
            destination = directory / name
            if member.issym() and LIBRARY.fullmatch(name) and LIBRARY.fullmatch(member.linkname):
                destination.symlink_to(member.linkname)
            elif member.isfile():
                with bundle.extractfile(member) as source, destination.open("xb") as out:
                    shutil.copyfileobj(source, out)
                destination.chmod(0o755 if name == "llama-server" else 0o644)
            else:
                raise ValueError("Unexpected file type in runner archive.")
    verify_version(directory)
    (directory / "release.sha256").write_text(DIGEST + "\n")


def install(root, archive):
    root.mkdir(parents=True, exist_ok=True, mode=0o700)
    dest = root / VERSION
    with (root / ".llama-setup.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        if dest.exists():
            if (dest / "release.sha256").read_text().strip() != DIGEST:
                raise ValueError("Existing runner has an unexpected release marker.")
            verify_version(dest)
            return dest
        with tempfile.TemporaryDirectory(dir=root) as work:
            staging = Path(work) / VERSION
            if archive is None:
                archive = Path(work) / "release.tar.gz"
                with urllib.request.urlopen(URL, timeout=60) as source, archive.open("xb") as out:
                    shutil.copyfileobj(source, out)
            stage(archive, staging)
            staging.rename(dest)
        return dest


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--archive", type=Path, help="Use an existing official release archive.")
    parser.add_argument("--root", type=Path, default=ROOT)
    parser.add_argument("--with-model", action="store_true", help="Install the pinned 4B weights and vision projector in the shared Hugging Face cache.")
    args = parser.parse_args()
    if (platform.system(), platform.machine()) != ("Darwin", "arm64"):
        parser.exit(1, "This runner package requires an Apple Silicon Mac.\n")
    os.umask(0o077)
    try:
        print(install(args.root, args.archive) / "llama-server")
        if args.with_model:
            install_weights()
    except (OSError, tarfile.TarError, ValueError, subprocess.SubprocessError) as error:
        parser.exit(1, str(error) + "\n")
