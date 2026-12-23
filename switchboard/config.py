"""Switchboard's own settings (config.toml). Everything PC-specific lives here, never in the code."""
from __future__ import annotations

import os
import tomllib
from dataclasses import dataclass, field
from pathlib import Path

from .joinfile import Program, program_from_dict


class ConfigError(ValueError):
    pass


@dataclass
class HomeConfig:
    """An optional app that holds the GPU by default and lends it out (see LEND_API.md). Off unless you turn it on."""
    enabled: bool = False
    name: str = "Home"                     # shown in the tray, patch bay and phone page
    url: str = "http://127.0.0.1:8421"     # where its lend API answers
    lend_path: str = "/api/gpu-lend"
    headers: dict = field(default_factory=dict)  # extra headers its API wants, e.g. {"X-Requested-By" = "switchboard"}
    pause_file: str = ""                   # optional file that tells its watchdog to stand down during a full stop
    processes: list = field(default_factory=list)  # what a full stop ends, e.g. ["my_renderer.py"]
    start_task: str = ""                   # a Windows scheduled task that starts it, or...
    start_command: str = ""                # ...a command line
    start_cwd: str = ""
    lend_step_min: float = 10              # each lend request asks for this long; a crashed Switchboard frees it by then
    renew_every_min: float = 5
    break_limit_min: float = 60            # one GPU break, all jobs in it
    rest_between_breaks_min: float = 10    # it gets the GPU back for at least this long between breaks
    ready_timeout_min: float = 6           # how long it may take to free the GPU after a lend starts


@dataclass
class OllamaConfig:
    enabled: bool = True
    url: str = "http://127.0.0.1:11434"
    start_command: str = ""                # e.g. the Ollama app's path; empty = no Start button
    process: str = "ollama*.exe"          # matches "ollama app.exe" and "ollama.exe"


@dataclass
class MemoryConfig:
    min_free_ram_gb: float = 4.0           # always keep this much system RAM free when a job starts
    min_free_vram_gb: float = 2.0          # and this much GPU memory, for heavy GPU jobs
    nvidia_smi: str = "nvidia-smi"


@dataclass
class ServerConfig:
    listen: str = "127.0.0.1"              # "0.0.0.0" = the phone page answers on the home network too
    port: int = 8400
    phone_page: bool = True
    allowed_networks: list = field(default_factory=lambda: ["127.0.0.0/8", "::1/128", "192.168.0.0/16", "10.0.0.0/8",
                                                            "172.16.0.0/12", "100.64.0.0/10"])
    allowed_hostnames: list = field(default_factory=list)  # extra names for the Host header, e.g. your PC's name


@dataclass
class Config:
    join_dirs: list = field(default_factory=list)
    join_files: list = field(default_factory=list)
    programs_dir: str = "programs"         # folder of *.toml join files kept beside Switchboard
    state_file: str = ""
    poll_seconds: float = 5.0
    lock_while_running: list = field(default_factory=list)  # program names; while one runs, the GPU queue waits
    home: HomeConfig = field(default_factory=HomeConfig)
    ollama: OllamaConfig = field(default_factory=OllamaConfig)
    memory: MemoryConfig = field(default_factory=MemoryConfig)
    server: ServerConfig = field(default_factory=ServerConfig)
    inline_programs: list = field(default_factory=list)
    path: str = ""

    def join_file_list(self) -> list[str]:
        files = [str(f) for f in self.join_files]
        if self.programs_dir and Path(self.programs_dir).is_dir():
            files += sorted(str(p) for p in Path(self.programs_dir).glob("*.toml"))
        return files


def _fill(obj, data: dict, where: str):
    for k, v in data.items():
        if not hasattr(obj, k):
            raise ConfigError(f"{where}: unknown setting '{k}'")
        cur = getattr(obj, k)
        if isinstance(cur, bool) and not isinstance(v, bool):
            raise ConfigError(f"{where}: '{k}' must be true or false")
        if isinstance(cur, (int, float)) and not isinstance(cur, bool):
            if not isinstance(v, (int, float)) or isinstance(v, bool):
                raise ConfigError(f"{where}: '{k}' must be a number")
            v = type(cur)(v) if isinstance(cur, float) else v
        if isinstance(cur, str) and not isinstance(v, str):
            raise ConfigError(f"{where}: '{k}' must be text")
        if isinstance(cur, list) and not isinstance(v, list):
            raise ConfigError(f"{where}: '{k}' must be a list")
        if isinstance(cur, dict) and not isinstance(v, dict):
            raise ConfigError(f"{where}: '{k}' must be a table")
        if isinstance(v, str):
            v = os.path.expandvars(v)
        setattr(obj, k, v)


def default_state_file() -> str:
    base = os.environ.get("LOCALAPPDATA") or os.path.join(Path.home(), ".local", "state")
    return os.path.join(base, "Switchboard", "state.json")


def from_dict(data: dict, path: str = "config") -> Config:
    cfg = Config(path=path)
    data = dict(data)
    sections = {"home": cfg.home, "ollama": cfg.ollama, "memory": cfg.memory, "server": cfg.server}
    for name, obj in sections.items():
        sec = data.pop(name, None)
        if sec is not None:
            if not isinstance(sec, dict):
                raise ConfigError(f"{path}: [{name}] must be a section")
            _fill(obj, sec, f"{path} [{name}]")
    progs = data.pop("program", [])
    if not isinstance(progs, list):
        raise ConfigError(f"{path}: [[program]] entries must be a list")
    _fill(cfg, data, path)
    base = Path(path).parent if path and path != "config" else Path.cwd()
    if cfg.programs_dir and not Path(cfg.programs_dir).is_absolute():
        cfg.programs_dir = str(base / cfg.programs_dir)
    cfg.join_files = [str(base / f) if not Path(f).is_absolute() else f for f in cfg.join_files]
    cfg.inline_programs = [program_from_dict(p, f"{path} [[program]] #{i + 1}") for i, p in enumerate(progs)]
    if not cfg.state_file:
        cfg.state_file = default_state_file()
    s = cfg.home
    if not 1 <= s.break_limit_min <= 24 * 60:
        raise ConfigError(f"{path} [home]: break_limit_min must be 1 to 1440")
    if not 1 <= s.lend_step_min <= 60:
        raise ConfigError(f"{path} [home]: lend_step_min must be 1 to 60")
    if not 0.5 <= s.renew_every_min < s.lend_step_min:
        raise ConfigError(f"{path} [home]: renew_every_min must be shorter than lend_step_min")
    if not 1 <= cfg.server.port <= 65535:
        raise ConfigError(f"{path} [server]: port must be 1 to 65535")
    if cfg.poll_seconds < 1:
        raise ConfigError(f"{path}: poll_seconds must be 1 or more")
    return cfg


def find_config(explicit: str | None = None) -> str | None:
    cands = []
    if explicit:
        cands.append(explicit)
    if os.environ.get("SWITCHBOARD_CONFIG"):
        cands.append(os.environ["SWITCHBOARD_CONFIG"])
    cands.append(str(Path(__file__).resolve().parent.parent / "config.toml"))
    cands.append(str(Path.cwd() / "config.toml"))
    appdata = os.environ.get("APPDATA")
    if appdata:
        cands.append(os.path.join(appdata, "Switchboard", "config.toml"))
    for c in cands:
        if Path(c).is_file():
            return c
    if explicit:
        raise ConfigError(f"no config file at {explicit}")
    return None


def load(explicit: str | None = None) -> Config:
    path = find_config(explicit)
    if path is None:
        return from_dict({}, "config")
    try:
        data = tomllib.loads(Path(path).read_text(encoding="utf-8"))
    except tomllib.TOMLDecodeError as e:
        raise ConfigError(f"{path}: not valid TOML ({e})") from None
    return from_dict(data, path)


def all_programs(cfg: Config):
    """Join files found on disk plus [[program]] entries in config.toml. Returns (programs, problems)."""
    from .joinfile import discover

    progs, problems = discover(cfg.join_dirs, cfg.join_file_list())
    names = {p.key for p in progs}
    for p in cfg.inline_programs:
        if p.key in names:
            problems.append(f"{cfg.path}: '{p.name}' is also in a join file; the join file wins")
            continue
        progs.append(p)
        names.add(p.key)
    if cfg.ollama.enabled and "ollama" not in names:
        progs.append(ollama_program(cfg))
    return sorted(progs, key=lambda p: p.key), problems


def ollama_program(cfg: Config) -> Program:
    o = cfg.ollama
    port = int(o.url.rsplit(":", 1)[-1].split("/")[0]) if ":" in o.url.split("//", 1)[-1] else 11434
    d = {"name": "Ollama", "start": {"command": o.start_command or "ollama serve"}, "stop": {"kill": True},
         "process": o.process, "port": port, "status_url": o.url.rstrip("/") + "/api/version", "gpu": "heavy"}
    p = program_from_dict(d, f"{cfg.path} [ollama]")
    p.extra["builtin"] = "ollama"
    p.extra["can_start"] = bool(o.start_command)
    return p
