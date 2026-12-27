"""Manage the read-only Telegram bridge to Selflayer's personal vault."""
import argparse
import fcntl
import json
import os
from pathlib import Path
import re
import subprocess
import sys

import brain
from workflow_telegram import owner_config

HOME = Path.home() / ".hermes"
PLUGIN = "selflayer-memory"


def grants():
    return [p for p in (brain.ROOT / "grants").glob("hermes-telegram-*.json")
            if re.fullmatch(r"hermes-telegram-[0-9]+\.json", p.name)]


def status():
    try:
        _, owner = owner_config()
    except (OSError, ValueError):
        owner = None
    gateway = telegram = "offline"
    try:
        state = json.loads((HOME / "gateway_state.json").read_text())
        pid = int(state["pid"])
        if pid <= 1 or state.get("kind") != "hermes-gateway":
            raise ValueError("Invalid PID")
        os.kill(pid, 0)
        gateway = state.get("gateway_state", "unknown")
        telegram = state.get("platforms", {}).get("telegram", {}).get("state", "unknown")
    except (OSError, ValueError, KeyError, TypeError):
        pass
    return dict(gateway=gateway, telegram=telegram, configured=bool(owner),
                calendar=any(p.stem == f"hermes-telegram-{owner}" and p.with_suffix(".calendar").is_file() for p in grants()),
                connected=any(p.stem == f"hermes-telegram-{owner}" for p in grants()))


def manage(action):
    if action == "status":
        return status()
    brain.prepare()
    with (brain.ROOT / "hermes-memory.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        if action in ("calendar-on", "calendar-off"):
            _, owner = owner_config()
            target = next((p for p in grants() if p.stem == "hermes-telegram-" + owner),None)
            if target is None:
                raise ValueError("Connect the private owner in Selflayer first.")
            permission = target.with_suffix(".calendar")
            if action == "calendar-on":
                permission.touch(mode=0o600)
            else:
                permission.unlink(missing_ok=True)
        elif action == "connect":
            _, owner = owner_config()
            installer = Path(__file__).with_name("setup-hermes.py")
            result = subprocess.run([sys.executable, "-B", str(installer), "--plugin", PLUGIN, "--home", str(HOME)],
                                    capture_output=True, timeout=80)
            if result.returncode:
                raise ValueError("Hermes could not enable selflayer-memory. Check the Hermes plugin configuration.")
            client = "hermes-telegram-" + owner
            # Replace previous account bindings before granting a new owner access.
            for p in grants():
                if p.stem != client:
                    p.with_suffix(".calendar").unlink(missing_ok=True)
                    p.unlink()
            brain.grant(client, "personal", False)
        elif action == "disconnect":
            for p in grants():
                p.with_suffix(".calendar").unlink(missing_ok=True)
                p.unlink()
        else:
            raise ValueError("Unknown Hermes action")
    return status()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("status", "connect", "disconnect", "calendar-on", "calendar-off"))
    try:
        print(json.dumps(manage(parser.parse_args().action)))
    except (ValueError, OSError, subprocess.TimeoutExpired) as error:
        raise SystemExit(str(error))
