"""Supervise one user-started project check. EOF from Selflayer cancels its process group."""
import json
import os
import selectors
import signal
import subprocess
import sys
import time

LIMIT = 4096
DEADLINE = 300


def stop(child):
    try:
        os.killpg(child.pid, signal.SIGTERM)
    except ProcessLookupError:
        child.wait()
        return
    try:
        child.wait(1)
    except subprocess.TimeoutExpired:
        pass
    try:
        os.killpg(child.pid, signal.SIGKILL)
    except ProcessLookupError:
        pass
    child.wait()


def run(folder, commands, parent, deadline=DEADLINE):
    until = time.monotonic() + deadline
    tail = bytearray()
    status = "passed"
    for argv in commands:
        child = subprocess.Popen(argv, cwd=folder, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                 stderr=subprocess.STDOUT, start_new_session=True)
        try:
            os.set_blocking(child.stdout.fileno(), False)
            with selectors.DefaultSelector() as events:
                events.register(parent, selectors.EVENT_READ, "parent")
                events.register(child.stdout, selectors.EVENT_READ, "output")
                while True:
                    if time.monotonic() >= until:
                        status = "timed_out"
                        break
                    for key, _ in events.select(.2):
                        if key.data == "parent":
                            status = "cancelled"
                            break
                        block = os.read(child.stdout.fileno(), 4096)
                        if block:
                            tail.extend(block)
                            del tail[:-LIMIT]
                        else:
                            events.unregister(child.stdout)
                    if status == "cancelled":
                        break
                    code = child.poll()
                    if code is not None:
                        # A surviving grandchild may still hold stdout; drain available bytes,
                        # then reap the group without waiting for it to close the pipe.
                        while True:
                            try:
                                block = os.read(child.stdout.fileno(), 4096)
                            except BlockingIOError:
                                break
                            if not block:
                                break
                            tail.extend(block)
                            del tail[:-LIMIT]
                        status = "passed" if code == 0 else "failed"
                        break
        finally:
            # Stop descendants even when the test runner exited before them.
            stop(child)
            child.stdout.close()
        if status != "passed":
            break
    output = tail.decode("utf-8", "replace")
    output = "".join(c for c in output if c.isprintable() or c in "\n\t").strip()
    return {"state": status, "detail": output}


if __name__ == "__main__":
    try:
        result = run(sys.argv[1], json.loads(sys.argv[2]), sys.stdin.buffer)
    except (ValueError, OSError) as error:
        result = {"state": "failed", "detail": str(error)}
    print(json.dumps(result))
