"""Install Selflayer's pinned Apple Silicon runtime for MLX vision and decision training."""
import argparse
import fcntl
import hashlib
import os
from pathlib import Path
import platform
import shutil
import subprocess
import tempfile

ROOT = Path.home() / "Library/Application Support/Whisperpunk/Engine"
REQUIREMENTS = Path(__file__).resolve().parent / "recipes/requirements-mlx-mac.txt"
SMOKE = ("from mlx_vlm import stream_generate; from mlx_vlm.vision_cache import VisionFeatureCache; "
         "from unsloth_zoo.mlx import decision; import mlx.core as mx; "
         "assert hasattr(decision, 'load_trainable_decision_model'); assert (mx.array([2])+2).item()==4")


def choose_uv():
    paths = [Path.home() / ".local/bin/uv", shutil.which("uv"), "/opt/homebrew/bin/uv",
             Path.home() / "Library/Application Support/com.antonvice.murmur/tools/uv"]
    return next((str(p) for p in paths if p and os.path.isfile(p) and os.access(p, os.X_OK)), None)


def install(root, offline=False):
    uv = choose_uv()
    if not uv:
        raise ValueError("Install uv through Setup Models.command, then run MLX setup again.")
    release = hashlib.sha256(REQUIREMENTS.read_bytes()).hexdigest()[:16]
    package = root / "runtimes" / ("mlx-" + release)
    current = root / "venv"
    package.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    env = dict(os.environ, UV_CONCURRENT_DOWNLOADS="2", UV_CONCURRENT_INSTALLS="2")
    if offline:
        env["UV_OFFLINE"] = "1"
    with (root / ".mlx-setup.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        if current.exists() and not current.is_symlink():
            raise ValueError("A custom Engine/venv already exists. Choose a separate setup directory.")
        python = package / "bin/python"
        if not python.is_file():
            subprocess.run([uv, "venv", "--python", "3.13", package], check=True, env=env)
        marker = package / ".whisperpunk-verified"
        if not marker.is_file():
            subprocess.run([uv,"pip","install","--python",python,"--only-binary=:all:","-r",REQUIREMENTS],
                           check=True, env=env)
        subprocess.run([uv,"pip","check","--python",python], check=True, env=env)
        subprocess.run([python,"-IB","-c",SMOKE],check=True,timeout=120,
                       env=dict(env,HF_HUB_OFFLINE="1",TOKENIZERS_PARALLELISM="false"))
        marker.write_text(release+"\n")
        with tempfile.TemporaryDirectory(dir=root) as directory:
            link = Path(directory) / "active"
            link.symlink_to(package.relative_to(root), target_is_directory=True)
            os.replace(link, current)
        return current / "bin/python"


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=ROOT)
    parser.add_argument("--offline", action="store_true", help="Use the existing uv package cache")
    args = parser.parse_args()
    if (platform.system(), platform.machine()) != ("Darwin", "arm64"):
        parser.exit(1,"The MLX package requires an Apple Silicon Mac.\n")
    os.umask(0o077)
    try:
        print(install(args.root,args.offline))
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        parser.exit(1,str(exc)+"\n")
