"""Read-only, demand-driven host and local Docker samples for Punk Bar."""
import ctypes
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import threading
import time


def output(*argv, timeout=2):
    try:
        return subprocess.check_output(argv, timeout=timeout, stderr=subprocess.DEVNULL,
                                       text=True, errors="replace", env={**os.environ, "LC_ALL": "C"})
    except (OSError, subprocess.SubprocessError):
        return ""


def cpu_ticks():
    system = ctypes.CDLL("/usr/lib/libSystem.B.dylib")
    ticks = (ctypes.c_uint * 4)()
    count = ctypes.c_uint(4)
    port = system.mach_host_self()
    try:
        if system.host_statistics(port, 3, ticks, ctypes.byref(count)) == 0:
            return sum(ticks), ticks[2]
    finally:
        system.mach_port_deallocate(ctypes.c_uint.in_dll(system, "mach_task_self_").value, port)


def disk_bytes():
    registry = output("/usr/sbin/ioreg", "-r", "-c", "IOBlockStorageDriver", "-d", "1", "-l")
    values = re.findall(r'"Bytes \((?:Read|Write)\)"\s*=\s*(\d+)', registry)
    return sum(map(int, values)) if values else None


def rates(before, after):
    start, cpu, disk = before
    end, cur, byte_count = after
    usage = io = None
    if cpu and cur and cur[0] > cpu[0] and cur[1] >= cpu[1]:
        usage = round(100 * (1 - (cur[1] - cpu[1]) / (cur[0] - cpu[0])), 1)
    if end > start and disk is not None and byte_count is not None and byte_count >= disk:
        io = (byte_count - disk) / (end - start)
    return usage, io


def host_rows(listing):
    rows = []
    interpreters = {"python", "python3", "perl", "ruby", "bash", "zsh", "sh"}
    for line in listing.splitlines():
        fields = line.split(None, 5)
        if len(fields) != 6:
            continue
        pid, parent, uid, cpu, rss, path = fields
        name = os.path.basename(path)
        if name == "docker" and parent == str(os.getpid()):
            continue
        if not path.startswith("/") or path.startswith(("/System/", "/Library/Apple/", "/Library/PrivilegedHelperTools/com.apple.", "/usr/lib/", "/usr/libexec/", "/usr/sbin/", "/Applications/Safari.app/")):
            continue
        if path.startswith(("/bin/", "/sbin/", "/usr/bin/")) and not (int(uid) >= 500 and name in interpreters):
            continue
        # Keep app helpers individually identifiable. Interpreters commonly serve multiple projects.
        owner = re.search(r'/([^/]+)\.app/', path)
        label = owner[1] if owner else ""
        if name.lower().startswith(("python", "node")) and not label:
            parts = Path(path).parts
            if "bin" in parts:
                i = len(parts) - 1 - parts[::-1].index("bin")
                if i > 1:
                    label = parts[i-2] if parts[i-1] in ("venv", ".venv") else parts[i-1]
        rows.append(dict(name=name, detail=(label+" · " if label and label != name else "")+"PID "+pid,
                         cpu=float(cpu), ram=int(rss)*1024, container=False))
    return rows


def container_memory(value):
    amount = re.fullmatch(r'([\d.]+)\s*([KMGT]?i?B)', value.split("/")[0].strip(), re.I)
    if not amount:
        return 0
    unit = amount[2].upper()
    return int(float(amount[1]) * (1024 if "I" in unit else 1000) ** ("BKMGT".index(unit[0])))


def docker_rows():
    cli = next((p for p in ("/usr/local/bin/docker", "/opt/homebrew/bin/docker",
                            "/Applications/Docker.app/Contents/Resources/bin/docker") if os.access(p, os.X_OK)), None)
    if not cli:
        return [], "Unavailable"
    for path in dict.fromkeys(p.resolve() for p in (Path.home()/".docker/run/docker.sock", Path("/var/run/docker.sock"),
                              Path.home()/".orbstack/run/docker.sock", Path.home()/".colima/default/docker.sock")):
        if not path.is_socket():
            continue
        try:
            raw = subprocess.check_output([cli, "--host", "unix://"+str(path), "stats", "--no-stream",
                                           "--format", "{{json .}}"], stderr=subprocess.DEVNULL, timeout=6, text=True,
                                          env={"HOME":str(Path.home()), "PATH":"/usr/bin:/bin", "LC_ALL":"C"})
            rows = []
            for line in raw.splitlines():
                item = json.loads(line)
                rows.append(dict(name=item["Name"], detail="Docker container", container=True,
                                 cpu=float(item["CPUPerc"].rstrip("%")), ram=container_memory(item["MemUsage"])))
            return rows, str(len(rows))+" running"
        except (ValueError, KeyError, OSError, subprocess.SubprocessError):
            continue
    return [], "Offline"


class Monitor:
    def __init__(self):
        self.previous = None
        self.memory_total = None
        self.lock = threading.Lock()
        self.docker = (0, [], "Checking")
        self.docker_lock = threading.Lock()

    def update_docker(self):
        try:
            rows, status = docker_rows()
            self.docker = (time.monotonic(), rows, status)
        finally:
            self.docker_lock.release()

    def sample(self):
        with self.lock:
            now = time.monotonic()
            stamp, containers, docker_state = self.docker
            if now - stamp > 10 and self.docker_lock.acquire(blocking=False):
                threading.Thread(target=self.update_docker, daemon=True).start()
            if now - stamp > 25:
                containers, docker_state = [], "Checking"
            def counters():
                return time.monotonic(), cpu_ticks(), disk_bytes()
            if self.previous is None or now - self.previous[0] > 12:
                self.previous = counters()
                time.sleep(.16)
            current = counters()
            cpu, io = rates(self.previous, current)
            self.previous = current
            vm = output("/usr/bin/vm_stat")
            page = re.search(r"page size of (\d+)", vm)
            pages = dict(re.findall(r"^([^:\n]+):\s+(\d+)\.", vm, re.M))
            keys = ("Anonymous pages", "Pages wired down", "Pages occupied by compressor")
            used = int(page[1])*sum(int(pages[k]) for k in keys) if page and all(k in pages for k in keys) else None
            if not self.memory_total:
                self.memory_total = int(output("/usr/sbin/sysctl", "-n", "hw.memsize").strip() or 0)
            size = shutil.disk_usage("/System/Volumes/Data")
            gpu = re.findall(r'"Device Utilization %"\s*=\s*(\d+)', output("/usr/sbin/ioreg","-r","-c","IOAccelerator","-d","1","-l"))
            listing = output("/bin/ps","-A","-ww","-o","pid=,ppid=,uid=,pcpu=,rss=,comm=")
            rows = host_rows(listing) + containers
            def top(items, first, second):
                return sorted(items, key=lambda r: (r[first], r[second]), reverse=True)[:5]
            return dict(cpu=cpu, load=os.getloadavg()[0], ram=used, ramTotal=self.memory_total,
                        diskRate=io, diskFree=size.free, diskTotal=size.total, gpu=max(map(int,gpu),default=None),
                        docker=docker_state, processesOK=bool(listing), byCPU=top(rows,"cpu","ram"), byRAM=top(rows,"ram","cpu"),
                        dockerCPU=top(containers,"cpu","ram"), dockerRAM=top(containers,"ram","cpu"))
