"""Save the Mac's model-selection hardware profile in Selflayer's data directory."""

import json
import os
from pathlib import Path
import platform
import subprocess
import tempfile


def sysctl(name):
    return subprocess.check_output(
        ["/usr/sbin/sysctl", "-n", name], text=True, timeout=5
    ).strip()


def collect(basic):
    chip = basic["chip"]
    gpu_cores = None
    try:
        display_info = subprocess.check_output(
            ["/usr/sbin/system_profiler", "SPDisplaysDataType", "-json"], timeout=8
        )
        for gpu in json.loads(display_info).get("SPDisplaysDataType", []):
            if (
                gpu.get("sppci_model") == chip
                and str(gpu.get("sppci_cores", "")).isdecimal()
            ):
                gpu_cores = int(gpu["sppci_cores"])
                break
    except (OSError, ValueError, subprocess.SubprocessError):
        pass  # GPU topology is optional. Never substitute CPU cores for GPU cores.
    return {
        **basic,
        "gpu_cores": gpu_cores,
    }


def main():
    if platform.system() != "Darwin" or platform.machine() != "arm64":
        raise SystemExit("Hardware detection currently supports Apple Silicon Macs.")
    directory = Path(
        os.environ.get(
            "WHISPERPUNK_DATA_DIR",
            Path.home() / "Library/Application Support/com.antonvice.murmur",
        )
    )
    directory.mkdir(parents=True, exist_ok=True)
    destination = directory / "model-hardware.json"
    basic = {
        "architecture": platform.machine(), "chip": sysctl("machdep.cpu.brand_string"),
        "model": sysctl("hw.model"), "cpu_cores": int(sysctl("hw.physicalcpu")),
        "unified_memory_bytes": int(sysctl("hw.memsize")), "macos": platform.mac_ver()[0],
    }
    try:
        cached = json.loads(destination.read_text())
    except (OSError, ValueError):
        cached = None
    if isinstance(cached, dict) and all(cached.get(k) == v for k, v in basic.items()):
        print(json.dumps(cached))
        return
    contents = json.dumps(collect(basic), indent=2) + "\n"
    with tempfile.NamedTemporaryFile(
        mode="w", dir=directory, delete=False
    ) as staging:
        try:
            staging.write(contents)
            staging.flush()
            os.replace(staging.name, destination)
        finally:
            Path(staging.name).unlink(missing_ok=True)
    print(contents, end="")


if __name__ == "__main__":
    main()
