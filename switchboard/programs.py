"""Starting, stopping and checking one program from its join file, and the Ollama model unload."""
from __future__ import annotations

import time

from .joinfile import Program
from .ops import Proc, matches

STARTING_GRACE_S = 90  # a program that was just started gets this long to open its port before its light turns red


class Snapshot:
    """Task states and the process list, read once per poll and shared by every program."""

    def __init__(self, tasks: dict[str, str], procs: list[Proc]):
        self.tasks = tasks
        self.procs = procs

    def task_running(self, task: str | None) -> bool:
        return bool(task) and self.tasks.get(task.lower()) == "Running"

    def task_known(self, task: str | None) -> bool:
        return bool(task) and task.lower() in self.tasks

    def find(self, pattern: str | None) -> list[Proc]:
        if not pattern:
            return []
        return [p for p in self.procs if matches(pattern, p.name, p.cmdline)]


class ProgramControl:
    def __init__(self, ops, clock=time.time):
        self.ops = ops
        self.clock = clock
        self.launched: dict[str, int] = {}     # program key -> pid we started
        self.started_at: dict[str, float] = {}

    def snapshot(self) -> Snapshot:
        try:
            procs = self.ops.processes()
        except Exception:
            procs = []
        return Snapshot(self.ops.task_states(), procs)

    def running(self, prog: Program, snap: Snapshot) -> bool:
        if snap.task_running(prog.start.task):
            return True
        if prog.process and snap.find(prog.process):
            return True
        pid = self.launched.get(prog.key)
        if pid is not None:
            if self.ops.pid_alive(pid):
                return True
            self.launched.pop(prog.key, None)
        return False

    def status(self, prog: Program, snap: Snapshot) -> str:
        """on, off, starting or trouble (running but its port or status page is silent)."""
        run = self.running(prog, snap)
        if prog.port or prog.status_url:
            up = self._answers(prog)
            if up:
                return "on"
            if run:
                since = self.clock() - self.started_at.get(prog.key, 0)
                return "starting" if since < STARTING_GRACE_S else "trouble"
            return "off"
        return "on" if run else "off"

    def _answers(self, prog: Program) -> bool:
        if prog.port and not self.ops.port_open(prog.port):
            return False
        if prog.status_url:
            status, _ = self.ops.http_json("GET", prog.status_url, timeout=3)
            return 200 <= status < 300
        return True

    def start(self, prog: Program) -> str:
        if prog.extra.get("builtin") == "ollama" and not prog.extra.get("can_start"):
            raise RuntimeError("set [ollama] start_command in config.toml to start Ollama from here")
        a = prog.start
        self.started_at[prog.key] = self.clock()
        if a.task:
            self.ops.run_task(a.task)
            return f"started task {a.task}"
        pid = self.ops.launch(a.command, a.cwd)
        self.launched[prog.key] = pid
        return f"started {prog.name} (process {pid})"

    def stop(self, prog: Program, snap: Snapshot | None = None) -> str:
        snap = snap or self.snapshot()
        a = prog.stop
        did = []
        if a.task:
            if snap.task_running(a.task) or not snap.task_known(a.task):
                try:
                    self.ops.end_task(a.task)
                    did.append(f"stopped task {a.task}")
                except Exception as e:  # the task may have ended already; the process clean-up below still runs
                    did.append(str(e))
        if a.command:
            code = self.ops.run_command(a.command, a.cwd)
            did.append(f"ran its stop command (exit {code})")
        # A cmd wrapper's child can outlive its task, so whatever still matches is ended too.
        pids = [p.pid for p in snap.find(prog.process)] if prog.process else []
        mine = self.launched.pop(prog.key, None)
        if mine is not None and self.ops.pid_alive(mine) and mine not in pids:
            pids.append(mine)
        if pids:
            self.ops.kill_tree(pids)
            did.append(f"ended {len(pids)} process(es)")
        self.started_at.pop(prog.key, None)
        return "; ".join(did) or "it wasn't running"


class Ollama:
    def __init__(self, url: str, ops):
        self.url = url.rstrip("/")
        self.ops = ops

    def loaded(self) -> list[dict]:
        status, data = self.ops.http_json("GET", self.url + "/api/ps", timeout=5)
        if status != 200 or not isinstance(data, dict):
            return []
        return [m for m in data.get("models") or [] if isinstance(m, dict) and (m.get("model") or m.get("name"))]

    def unload_all(self) -> list[str]:
        """Asks Ollama to drop every loaded model now (keep_alive 0). Returns the names it unloaded."""
        done = []
        for m in self.loaded():
            name = m.get("model") or m.get("name")
            status, _ = self.ops.http_json("POST", self.url + "/api/generate", body={"model": name, "keep_alive": 0},
                                           timeout=30)
            if status == 200:
                done.append(name)
        return done
