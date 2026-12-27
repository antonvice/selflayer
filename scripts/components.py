"""Verify vendored source offline, or import a reviewed commit from a component checkout."""
import argparse
from hashlib import sha256
import json
from pathlib import Path
import subprocess

ROOT = Path(__file__).resolve().parents[1]
LOCK = ROOT / "components.lock.json"
NAMES = ("selfdive", "punkbar", "whisperpunk-dictation")


def git(repo, *args):
    return subprocess.check_output(["git", "-C", str(repo), *args])


def check(lock):
    mismatches = []
    for name, component in lock.items():
        for file, digest in component["files"].items():
            path = ROOT / file
            if not path.is_file() or sha256(path.read_bytes()).hexdigest() != digest:
                mismatches.append(f"{name} · {file}")
    if mismatches:
        raise SystemExit("Component drift\n" + "\n".join(mismatches))


def vendor(lock, name, repo):
    rev = git(repo, "rev-parse", "HEAD").decode().strip()
    if git(repo, "status", "--porcelain"):
        raise SystemExit("Commit or set aside local component changes first.")
    if git(repo, "show", rev + ":component.name").decode().strip() != name:
        raise SystemExit("Wrong component checkout.")
    paths = git(repo, "show", rev + ":component.files").decode().splitlines()
    other = {p for k, entry in lock.items() if k != name for p in entry["files"]}
    old = lock.get(name, {}).get("files", {})
    if not paths or old.keys() - set(paths):
        raise SystemExit("Review file removals explicitly before updating the lock.")
    updates = {}
    for file in paths:
        p = ROOT / file
        if (p.resolve() != p or not p.is_relative_to(ROOT)
                or p.relative_to(ROOT).parts[0] not in {"native", "integrations", "scripts", "src-tauri", "tests", "web"}
                or file in other or file == "scripts/components.py"):
            raise SystemExit(f"Invalid or overlapping component file: {file}")
        data = git(repo, "show", rev + ":" + file)
        if p.exists() and file not in old and p.read_bytes() != data:
            raise SystemExit(f"Cannot replace unowned file: {file}")
        updates[p] = data
    for p, data in updates.items():
        if not p.exists() or p.read_bytes() != data:
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_bytes(data)
    lock[name] = {"commit": rev, "files": {str(p.relative_to(ROOT)): sha256(b).hexdigest()
                                          for p, b in updates.items()}}
    LOCK.write_text(json.dumps(lock, indent=2, sort_keys=True) + "\n")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--vendor", choices=NAMES)
    parser.add_argument("--from-dir", type=Path)
    args = parser.parse_args()
    lock = json.loads(LOCK.read_text()) if LOCK.exists() else {}
    check(lock)
    if args.vendor:
        if not args.from_dir:
            parser.error("--vendor requires --from-dir")
        vendor(lock, args.vendor, args.from_dir)
        check(lock)
    elif set(lock) != set(NAMES):
        raise SystemExit("Missing component lock")
    for name, entry in lock.items():
        print(name, entry["commit"][:12], len(entry["files"]), "files verified")
