"""Install the local multimodal search runtime, independently of dictation and Hermes."""
import os
from pathlib import Path
import shutil
import subprocess
import sys

sys.dont_write_bytecode = True

ROOT = Path.home() / "Library/Application Support/Whisperpunk/Search"


def main():
    os.umask(0o077)
    ROOT.mkdir(parents=True, exist_ok=True)
    uv = shutil.which("uv") or next((str(p) for p in (
        Path.home() / ".local/bin/uv", Path("/opt/homebrew/bin/uv"),
        Path.home() / "Library/Application Support/com.antonvice.murmur/tools/uv"
    ) if p.is_file()), None)
    if not uv:
        raise SystemExit("Install uv, then run this setup again.")
    python = ROOT / "venv/bin/python"
    if not python.is_file():
        subprocess.run([uv, "venv", "--python", "3.12", python.parents[1]], check=True)
    install = [uv, "pip", "install", "--python", python]
    subprocess.run([*install, "pillow", "pypdf", "pypdfium2", "openpyxl",
                    "faiss-cpu==1.16.0", "watchfiles==1.3.0", "psutil", "pyzmq", "msgpack"], check=True)
    # Selflayer maintains the index. Studio serves its embeddings.
    subprocess.run([*install, "--no-deps", "leann-core==0.3.9", "leann-backend-ivf==0.3.9"], check=True)


if __name__ == "__main__":
    main()
