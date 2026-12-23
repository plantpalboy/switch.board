"""Join files: a small switchboard.toml in each program's folder that tells Switchboard how to run it.

    name = "video-batch"
    start = { task = "VideoBatch" }            # or { command = "python -m video_batch run", cwd = "C:/..." }
    stop = { task = "VideoBatch" }             # or { command = "..." } or { kill = true }
    process = "video_batch"                    # optional: text in its command line, to find and end it
    port = 8470                                # optional, for the status light
    status_url = "http://127.0.0.1:8470/api/status"   # optional
    gpu = "heavy"                              # heavy, light or none
    run_for = "until-done"                     # or "30m": how long one GPU turn lasts
    needs_ram_gb = 6                           # optional: free system RAM it needs to start
    needs_vram_gb = 12                         # optional: free GPU memory it needs to start
"""
from __future__ import annotations

import os
import re
import tomllib
from dataclasses import dataclass, field
from pathlib import Path

from .durations import parse_run_for

GPU_KINDS = ("heavy", "light", "none")
NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._ -]{0,47}$")
RESERVED = {"home", "all", "gpu"}


class JoinFileError(ValueError):
    pass


@dataclass
class Action:
    task: str | None = None
    command: str | None = None
    cwd: str | None = None
    kill: bool = False

    def describe(self) -> str:
        if self.task:
            return f"task {self.task}"
        if self.command:
            return f"command {self.command}"
        if self.kill:
            return "end its processes"
        return "nothing"


@dataclass
class Program:
    name: str
    start: Action
    stop: Action
    process: str | None = None
    port: int | None = None
    status_url: str | None = None
    gpu: str = "none"
    run_for: float | None = None  # seconds; None = until done
    needs_ram_gb: float = 0.0
    needs_vram_gb: float = 0.0
    source: str = ""
    extra: dict = field(default_factory=dict)

    @property
    def key(self) -> str:
        return self.name.lower()

    @property
    def uses_gpu(self) -> bool:
        return self.gpu in ("heavy", "light")


def _action(raw, what: str, where: str) -> Action:
    if raw is None:
        return Action()
    if isinstance(raw, str):  # start = "python run.py" is allowed as a short form
        return Action(command=raw)
    if not isinstance(raw, dict):
        raise JoinFileError(f"{where}: '{what}' must be a table like {{ task = \"Name\" }}")
    unknown = set(raw) - {"task", "command", "cwd", "kill"}
    if unknown:
        raise JoinFileError(f"{where}: '{what}' has unknown keys {sorted(unknown)}")
    a = Action(task=raw.get("task"), command=raw.get("command"), cwd=raw.get("cwd"), kill=bool(raw.get("kill", False)))
    if a.task is not None and not isinstance(a.task, str):
        raise JoinFileError(f"{where}: '{what}.task' must be text")
    if a.command is not None and not isinstance(a.command, str):
        raise JoinFileError(f"{where}: '{what}.command' must be text")
    if a.task and a.command:
        raise JoinFileError(f"{where}: '{what}' has both task and command; pick one")
    if a.cwd:
        a.cwd = os.path.expandvars(a.cwd)
    return a


def program_from_dict(d: dict, where: str = "join file") -> Program:
    if not isinstance(d, dict):
        raise JoinFileError(f"{where}: expected a table")
    name = d.get("name")
    if not isinstance(name, str) or not NAME_RE.match(name):
        raise JoinFileError(f"{where}: 'name' is missing or has odd characters")
    if name.lower() in RESERVED:
        raise JoinFileError(f"{where}: the name '{name}' is kept for Switchboard itself")
    start = _action(d.get("start"), "start", where)
    if not (start.task or start.command):
        raise JoinFileError(f"{where}: 'start' needs a task or a command")
    stop_raw = d.get("stop")
    stop = _action(stop_raw, "stop", where) if stop_raw is not None else None
    if stop is None or not (stop.task or stop.command or stop.kill):
        # Sensible default: stop the same task, or end the processes we started.
        stop = Action(task=start.task) if start.task else Action(kill=True)
    process = d.get("process")
    if process is not None and (not isinstance(process, str) or len(process.strip()) < 3):
        raise JoinFileError(f"{where}: 'process' must be text of 3 characters or more")
    if stop.kill and not process and not start.command:
        raise JoinFileError(f"{where}: stop by ending processes needs 'process' (text in its command line)")
    port = d.get("port")
    if port is not None and (not isinstance(port, int) or not 1 <= port <= 65535):
        raise JoinFileError(f"{where}: 'port' must be a number from 1 to 65535")
    status_url = d.get("status_url")
    if status_url is not None and not re.match(r"^https?://(127\.0\.0\.1|localhost|\[::1\])(:\d+)?/", str(status_url)):
        raise JoinFileError(f"{where}: 'status_url' must point at this PC (http://127.0.0.1:PORT/...)")
    gpu = str(d.get("gpu", "none")).lower()
    if gpu not in GPU_KINDS:
        raise JoinFileError(f"{where}: 'gpu' must be heavy, light or none")
    try:
        run_for = parse_run_for(d.get("run_for", "until-done"))
    except ValueError as e:
        raise JoinFileError(f"{where}: {e}") from None
    needs = {}
    for k in ("needs_ram_gb", "needs_vram_gb"):
        v = d.get(k, 0)
        if not isinstance(v, (int, float)) or isinstance(v, bool) or v < 0:
            raise JoinFileError(f"{where}: '{k}' must be a number of GB")
        needs[k] = float(v)
    known = {"name", "start", "stop", "process", "port", "status_url", "gpu", "run_for", "needs_ram_gb", "needs_vram_gb"}
    return Program(name=name, start=start, stop=stop, process=process, port=port, status_url=status_url, gpu=gpu,
                   run_for=run_for, source=where, extra={k: v for k, v in d.items() if k not in known}, **needs)


def load_join_file(path) -> Program:
    p = Path(path)
    try:
        data = tomllib.loads(p.read_text(encoding="utf-8"))
    except OSError as e:
        raise JoinFileError(f"{p}: can't read it ({e})") from None
    except tomllib.TOMLDecodeError as e:
        raise JoinFileError(f"{p}: not valid TOML ({e})") from None
    return program_from_dict(data, str(p))


def discover(dirs=(), files=(), max_depth: int = 2):
    """Finds join files. `dirs` are scanned for switchboard.toml up to `max_depth` folders deep (a projects folder
    holding one folder per repo is depth 1); `files` are loaded as they are (any name, e.g. programs/*.toml).

    Returns (programs, problems). A broken file is reported, never fatal, so one bad repo can't hide the rest.
    """
    found: list[Path] = []
    for f in files:
        found.append(Path(f))
    for d in dirs:
        root = Path(d)
        if not root.is_dir():
            continue
        base = len(root.parts)
        for here, subdirs, names in os.walk(root):
            depth = len(Path(here).parts) - base
            subdirs[:] = [s for s in subdirs if not s.startswith(".") and s not in ("node_modules", "venv", ".venv",
                                                                                   "__pycache__")]
            if depth >= max_depth:
                subdirs[:] = []
            if "switchboard.toml" in names:
                found.append(Path(here) / "switchboard.toml")
    programs: dict[str, Program] = {}
    problems: list[str] = []
    seen: set[str] = set()
    for f in found:
        key = str(f.resolve()) if f.exists() else str(f)
        if key in seen:
            continue
        seen.add(key)
        try:
            prog = load_join_file(f)
        except JoinFileError as e:
            problems.append(str(e))
            continue
        if prog.key in programs:
            problems.append(f"{f}: the name '{prog.name}' is already used by {programs[prog.key].source}; skipped")
            continue
        programs[prog.key] = prog
    return list(programs.values()), problems
