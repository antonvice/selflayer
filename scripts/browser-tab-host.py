#!/usr/bin/python3 -I
"""Bridge a Chrome native-messaging port to the running Selflayer search worker."""
import os
from pathlib import Path
import select
import socket
import sys

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))
from launcher_tabs import socket_path

ORIGIN = "chrome-extension://jdckfpfocnghdgkhdefcfgcclmpgmlle/"


def relay(index):
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as conn:
        conn.connect(str(socket_path(index)))
        while True:
            readable, _, _ = select.select([conn, sys.stdin.buffer], [], [])
            for source in readable:
                data = os.read(source.fileno(), 65536)
                if not data:
                    return
                if source is conn:
                    sys.stdout.buffer.write(data)
                    sys.stdout.buffer.flush()
                else:
                    conn.sendall(data)


if __name__ == "__main__" and sys.argv[1:2] == [ORIGIN]:
    index = Path(os.getenv("WHISPERPUNK_TAB_INDEX", str(Path.home() / "Library/Application Support/Whisperpunk/Search")))
    try:
        relay(index)
    except OSError as error:
        print(f"Selflayer tab connection unavailable (errno {error.errno}).", file=sys.stderr)
        sys.exit(1)
