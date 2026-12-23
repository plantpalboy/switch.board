"""The home program: an optional app that holds the GPU most of the time and lends it to other jobs.

Switchboard works fine without one: then the GPU is simply free and the queue gives it to one job at a time.

If you do have a long-running GPU app (an image or video renderer, a local model server, a render farm client), it
can become the "home program" by answering Switchboard's small lend API. See LEND_API.md for the whole protocol:

  GET  {url}{lend_path}   ->  {"lent": bool, "ready": bool, "who": str, "until": unix_seconds, "why_not_ready": str}
  POST {url}{lend_path}   <-  {"on": true, "who": "Switchboard: job", "minutes": 10}   (start or renew a lend)
                          <-  {"on": false}                                          (end the lend)

A lend runs out by itself after "minutes", so if Switchboard crashes the home program takes the GPU back on its own.

A full stop (optional) writes a pause file first if you set one, so a watchdog that restarts your app can stand
down, then ends the processes you listed. Start removes the pause file and runs your start task or command.
"""
from __future__ import annotations

import time
from pathlib import Path
from urllib.parse import urlparse

OUR_PAUSE_MARK = "Switchboard"
WHO_PREFIX = "Switchboard"


def who_for(job_name: str) -> str:
    return f"{WHO_PREFIX}: {job_name}"[:40]


def is_ours(who: str) -> bool:
    return (who or "").startswith(WHO_PREFIX)


class HomeUnit:
    def __init__(self, cfg, ops):
        self.cfg = cfg
        self.ops = ops

    @property
    def name(self) -> str:
        return self.cfg.name

    @property
    def port(self) -> int:
        return urlparse(self.cfg.url).port or 80

    @property
    def lend_url(self) -> str:
        return self.cfg.url.rstrip("/") + "/" + self.cfg.lend_path.lstrip("/")

    @property
    def pause_file(self) -> Path | None:
        return Path(self.cfg.pause_file) if self.cfg.pause_file else None

    @property
    def headers(self) -> dict:
        return {str(k): str(v) for k, v in (self.cfg.headers or {}).items()}

    # ---- the lend
    def lend_view(self):
        """{"lent", "ready", "who", "until", "why_not_ready"} or None when the home program doesn't answer."""
        status, data = self.ops.http_json("GET", self.lend_url, headers=self.headers, timeout=5)
        return data if status == 200 and isinstance(data, dict) else None

    def lend_on(self, who: str, minutes: float):
        """Starts or renews a lend. Returns (ok, message)."""
        status, data = self.ops.http_json("POST", self.lend_url,
                                          body={"on": True, "who": who, "minutes": round(minutes, 1)},
                                          headers=self.headers, timeout=10)
        if status == 200:
            return True, ""
        if status == 409 and isinstance(data, dict):
            return False, f"{self.name} said no: {data.get('error', 'busy')}"
        if status == 0:
            return False, f"{self.name} didn't answer"
        return False, f"{self.name} answered {status}"

    def lend_off(self) -> bool:
        status, _ = self.ops.http_json("POST", self.lend_url, body={"on": False}, headers=self.headers, timeout=10)
        return status == 200

    # ---- state
    def paused(self) -> bool:
        f = self.pause_file
        return bool(f and f.exists())

    def pause_is_ours(self) -> bool:
        f = self.pause_file
        try:
            return bool(f and f.read_text(encoding="utf-8", errors="replace").startswith(OUR_PAUSE_MARK))
        except OSError:
            return False

    def status(self) -> dict:
        alive = self.ops.port_open(self.port)
        view = self.lend_view() if alive else None
        return {
            "alive": alive,
            "paused": self.paused(),
            "lent": bool(view and view.get("lent")),
            "who": (view or {}).get("who", "") if view and view.get("lent") else "",
            "until": float((view or {}).get("until") or 0),
            "ready": bool(view and view.get("ready")),
            "why_not_ready": (view or {}).get("why_not_ready", ""),
        }

    # ---- full stop / start
    def full_stop(self) -> list[str]:
        """Pause file first (if set), then end the listed processes. Returns what happened, line by line."""
        if not self.cfg.processes and self.pause_file is None:
            raise RuntimeError("set [home] processes (and pause_file if a watchdog restarts it) in config.toml "
                               "before using a full stop")
        notes = []
        view = self.lend_view()
        if view and view.get("lent") and is_ours(view.get("who", "")):
            self.lend_off()
            notes.append("ended Switchboard's GPU break first")
        f = self.pause_file
        if f is not None:
            f.parent.mkdir(parents=True, exist_ok=True)
            if not f.exists():
                f.write_text(f"{OUR_PAUSE_MARK} stopped {self.name} at {time.strftime('%Y-%m-%d %H:%M')}. "
                             f"Press Start in Switchboard (or delete this file) to run it again.\n", encoding="utf-8")
                notes.append(f"wrote the pause file ({f.name})")
            else:
                notes.append("the pause file was already there")
        pids = []
        for pat in self.cfg.processes:
            for p in self.ops.find(pat):
                if p.pid not in pids:
                    pids.append(p.pid)
        if pids:
            self.ops.kill_tree(pids)
            notes.append(f"ended {len(pids)} {self.name} process(es)")
        else:
            notes.append(f"no {self.name} processes were running")
        return notes

    def start(self, force: bool = False) -> list[str]:
        notes = []
        f = self.pause_file
        if f is not None and f.exists():
            if not self.pause_is_ours() and not force:
                raise RuntimeError("the pause file was made by something else; use Start again with force to "
                                   "remove it anyway")
            f.unlink(missing_ok=True)
            notes.append("removed the pause file")
        if self.cfg.start_task:
            self.ops.run_task(self.cfg.start_task)
            notes.append(f"ran the '{self.cfg.start_task}' task")
        elif self.cfg.start_command:
            self.ops.launch(self.cfg.start_command, self.cfg.start_cwd or None)
            notes.append(f"started {self.name}")
        elif not notes:
            raise RuntimeError("set [home] start_task or start_command in config.toml to start it from Switchboard")
        return notes
