"""Everything that touches the PC: scheduled tasks, processes, ports, HTTP, RAM and GPU memory.

The rest of Switchboard only talks to an Ops object, so the tests swap in a fake one and run anywhere.
"""
from __future__ import annotations

import csv
import fnmatch
import io
import json
import os
import socket
import subprocess
import sys
import urllib.error
import urllib.request
from dataclasses import dataclass

GB = 1024 ** 3
_NO_WINDOW = 0x08000000 if sys.platform == "win32" else 0
_NEW_GROUP = 0x00000200 if sys.platform == "win32" else 0


@dataclass
class Proc:
    pid: int
    name: str
    cmdline: str


class OpsError(RuntimeError):
    pass


def matches(pattern: str, name: str, cmdline: str) -> bool:
    """A process matches when the pattern appears in its command line, or names it.

    Plain text is looked for anywhere in the command line ("my_renderer.py"). With * or ? it is a wildcard tried on the
    process name and anywhere in the command line ("ollama*.exe", "*server*main.py"). Case never matters.
    """
    p = (pattern or "").strip().lower()
    if not p:
        return False
    name, cmd = (name or "").lower(), (cmdline or "").lower().replace("/", "\\")
    p = p.replace("/", "\\")
    if any(c in p for c in "*?["):
        return fnmatch.fnmatchcase(name, p) or fnmatch.fnmatchcase(cmd, f"*{p}*")
    return p in cmd or p == name


def parse_schtasks_csv(text: str) -> dict[str, str]:
    """`schtasks /Query /FO CSV /NH` -> {task name (lower case, no folder): status}. A task listed once per trigger
    counts as Running if any of its rows says so."""
    out: dict[str, str] = {}
    for row in csv.reader(io.StringIO(text)):
        if len(row) < 3 or not row[0] or row[0].startswith("INFO:"):
            continue
        name = row[0].strip().rsplit("\\", 1)[-1].lower()
        status = row[2].strip()
        if out.get(name) != "Running":
            out[name] = status
    return out


def parse_nvidia_smi(text: str):
    """`nvidia-smi --query-gpu=memory.total,memory.used --format=csv,noheader,nounits` -> (total_gb, free_gb) of the
    first GPU, or None."""
    for line in text.strip().splitlines():
        parts = [p.strip() for p in line.split(",")]
        if len(parts) >= 2:
            try:
                total, used = float(parts[0]), float(parts[1])
            except ValueError:
                continue
            return round(total / 1024, 2), round(max(total - used, 0) / 1024, 2)
    return None


class SystemOps:
    """The real thing, for Windows. Methods that need Windows say so when called elsewhere instead of crashing."""

    def __init__(self, nvidia_smi: str = "nvidia-smi"):
        self.nvidia_smi = nvidia_smi
        self._children: dict[int, subprocess.Popen] = {}

    # ---- scheduled tasks
    def _schtasks(self, *args, timeout=20) -> subprocess.CompletedProcess:
        if sys.platform != "win32":
            raise OpsError("scheduled tasks only exist on Windows")
        return subprocess.run(["schtasks", *args], capture_output=True, text=True, timeout=timeout,
                              creationflags=_NO_WINDOW)

    def task_states(self) -> dict[str, str]:
        if sys.platform != "win32":
            return {}
        try:
            r = self._schtasks("/Query", "/FO", "CSV", "/NH")
        except (OSError, subprocess.SubprocessError):
            return {}
        return parse_schtasks_csv(r.stdout)

    def run_task(self, name: str):
        r = self._schtasks("/Run", "/TN", name)
        if r.returncode != 0:
            raise OpsError(f"couldn't start task '{name}': {(r.stderr or r.stdout).strip()[:200]}")

    def end_task(self, name: str):
        r = self._schtasks("/End", "/TN", name)
        if r.returncode != 0:
            raise OpsError(f"couldn't stop task '{name}': {(r.stderr or r.stdout).strip()[:200]}")

    # ---- processes
    def launch(self, command: str, cwd: str | None = None) -> int:
        try:
            p = subprocess.Popen(command, cwd=cwd or None, shell=sys.platform != "win32",
                                 stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                 creationflags=_NO_WINDOW | _NEW_GROUP)
        except OSError as e:
            raise OpsError(f"couldn't run '{command}': {e}") from None
        self._children[p.pid] = p
        return p.pid

    def pid_alive(self, pid: int) -> bool:
        p = self._children.get(pid)
        if p is not None:
            if p.poll() is None:
                return True
            self._children.pop(pid, None)
            return False
        try:
            import psutil
            return psutil.pid_exists(pid) and psutil.Process(pid).status() != psutil.STATUS_ZOMBIE
        except Exception:
            return False

    def processes(self) -> list[Proc]:
        """Every process except Switchboard itself and the programs that started it."""
        import psutil
        me = {os.getpid()}
        try:
            me |= {p.pid for p in psutil.Process().parents()}
        except Exception:
            pass
        out = []
        for p in psutil.process_iter(["pid", "name", "cmdline"]):
            try:
                if p.info["pid"] in me:
                    continue
                out.append(Proc(p.info["pid"], p.info.get("name") or "", " ".join(p.info.get("cmdline") or [])))
            except Exception:
                continue
        return out

    def find(self, pattern: str) -> list[Proc]:
        return [p for p in self.processes() if matches(pattern, p.name, p.cmdline)]

    def kill_tree(self, pids):
        import psutil
        procs = []
        for pid in pids:
            try:
                parent = psutil.Process(pid)
                procs += parent.children(recursive=True) + [parent]
            except psutil.Error:
                continue
        for p in procs:
            try:
                p.kill()
            except psutil.Error:
                pass
        psutil.wait_procs(procs, timeout=5)

    def run_command(self, command: str, cwd: str | None = None, timeout: float = 60) -> int:
        r = subprocess.run(command, cwd=cwd or None, shell=True, capture_output=True, timeout=timeout,
                           creationflags=_NO_WINDOW)
        return r.returncode

    # ---- network
    def port_open(self, port: int, host: str = "127.0.0.1", timeout: float = 0.4) -> bool:
        try:
            with socket.create_connection((host, port), timeout=timeout):
                return True
        except OSError:
            return False

    def http_json(self, method: str, url: str, body=None, headers=None, timeout: float = 5):
        """Returns (status, parsed JSON or None). Network failures give status 0."""
        data = None if body is None else json.dumps(body).encode()
        h = {"Content-Type": "application/json"} if body is not None else {}
        h.update(headers or {})
        req = urllib.request.Request(url, data=data, headers=h, method=method)
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                raw = r.read()
                status = r.status
        except urllib.error.HTTPError as e:
            raw, status = e.read(), e.code
        except (urllib.error.URLError, OSError, ValueError):
            return 0, None
        try:
            return status, (json.loads(raw) if raw else None)
        except ValueError:
            return status, None

    # ---- memory
    def ram(self):
        """(total_gb, available_gb)."""
        import psutil
        vm = psutil.virtual_memory()
        return round(vm.total / GB, 2), round(vm.available / GB, 2)

    def vram(self):
        """(total_gb, free_gb) of the first NVIDIA GPU, or None when nvidia-smi can't be run."""
        try:
            r = subprocess.run([self.nvidia_smi, "--query-gpu=memory.total,memory.used", "--format=csv,noheader,nounits"],
                               capture_output=True, text=True, timeout=10, creationflags=_NO_WINDOW)
        except (OSError, subprocess.SubprocessError):
            return None
        return parse_nvidia_smi(r.stdout) if r.returncode == 0 else None
