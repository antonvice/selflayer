"""Register Selflayer's opt-in native host for a local Chrome profile."""
import argparse
import json
import os
from pathlib import Path
import tempfile

DEFAULT = Path.home() / "Library/Application Support/Google/Chrome/NativeMessagingHosts"
NAME = "com.antonvice.whisperpunk.tabs"
ORIGIN = "chrome-extension://jdckfpfocnghdgkhdefcfgcclmpgmlle/"


def install(directory, host):
    host = host.resolve(strict=True)
    if not host.is_file() or not os.access(host, os.X_OK):
        raise ValueError("The Selflayer native host needs to be executable.")
    directory.mkdir(parents=True, exist_ok=True)
    dest = directory / (NAME + ".json")
    entry = dict(name=NAME, description="Selflayer open-tab search", path=str(host),
                 type="stdio", allowed_origins=[ORIGIN])
    with tempfile.NamedTemporaryFile(mode="w", dir=directory, delete=False) as out:
        try:
            json.dump(entry, out, indent=2)
            out.write("\n")
            out.flush()
            os.replace(out.name, dest)
        finally:
            Path(out.name).unlink(missing_ok=True)
    return dest


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--directory", type=Path, default=DEFAULT)
    parser.add_argument("--host", type=Path, default=Path(__file__).resolve().with_name("browser-tab-host.py"))
    args = parser.parse_args()
    try:
        print(install(args.directory, args.host))
    except (OSError, ValueError) as exc:
        parser.exit(1, str(exc) + "\n")
