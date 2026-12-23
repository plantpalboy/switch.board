"""The engine: reads every program's state on a timer, runs the GPU queue, and answers the tray, the patch bay, the
phone page and the `switchboard` command. One lock guards it all, so they never trip over each other."""
from __future__ import annotations

import json
import os
import threading
import time
from collections import deque
from pathlib import Path

from . import memory
from .config import Config, all_programs
from .durations import parse_run_for
from .programs import Ollama, ProgramControl
from .home import HomeUnit, is_ours
from .turns import TurnQueue

HOME_KEY = "home"
EXPECT_WINDOW_S = 180  # a program stopped by Switchboard within this long isn't "fell over"


class Engine:
    def __init__(self, cfg: Config, ops, clock=time.time):
        self.cfg = cfg
        self.ops = ops
        self.clock = clock
        self.lock = threading.RLock()
        self.events: deque[str] = deque(maxlen=60)
        self.control = ProgramControl(ops, clock)
        self.home = HomeUnit(cfg.home, ops) if cfg.home.enabled else None
        self.ollama = Ollama(cfg.ollama.url, ops) if cfg.ollama.enabled else None
        self.programs: dict = {}
        self.problems: list[str] = []
        self.status: dict[str, str] = {}
        self.home_status: dict = {}
        self.reading = memory.Reading()
        self.fell_over: dict[str, float] = {}
        self.expected_stop: dict[str, float] = {}
        self._stop = threading.Event()
        self._thread = None
        self.reload_programs()
        self.queue = TurnQueue(self.programs, self.control, self.home, self.ollama, ops, cfg, clock=clock,
                               log=self.note, save=self._save_state, lock_reason=self.gpu_lock_reason)
        self.queue.restore(self._load_state().get("queue") or {})
        self.last_poll = 0.0

    # ---- log
    def note(self, text: str):
        line = f"{time.strftime('%H:%M:%S', time.localtime(self.clock()))}  {text}"
        self.events.appendleft(line)

    # ---- programs
    def reload_programs(self):
        progs, problems = all_programs(self.cfg)
        with self.lock:
            self.programs.clear()
            self.programs.update({p.key: p for p in progs})
            self.problems = problems
        for p in problems:
            self.note(f"join file problem: {p}")

    def names(self) -> list[str]:
        out = [self.home.name] if self.home else []
        return out + [p.name for p in self.programs.values()]

    def _prog(self, name: str):
        if self._is_home(name):
            return None
        key = name.strip().lower()
        p = self.programs.get(key)
        if p is None:
            raise KeyError(f"no program called '{name}'. Known: {', '.join(self.names())}")
        return p

    def _is_home(self, name: str) -> bool:
        key = name.strip().lower()
        return bool(self.home) and key in (HOME_KEY, self.home.name.strip().lower())

    # ---- polling
    def poll(self):
        with self.lock:
            snap = self.control.snapshot()
            now = self.clock()
            for key, prog in self.programs.items():
                new = self.control.status(prog, snap)
                old = self.status.get(key)
                if prog.port and old == "on" and new in ("off", "trouble"):
                    cur = self.queue.s.current
                    planned = now - self.expected_stop.get(key, 0) < EXPECT_WINDOW_S or (cur and cur.key == key)
                    if not planned:
                        self.fell_over[key] = now
                        self.note(f"{prog.name} stopped and nobody stopped it on purpose")
                if new == "on":
                    self.fell_over.pop(key, None)
                self.status[key] = new
            if self.home:
                was = self.home_status.get("alive")
                self.home_status = self.home.status()
                if was and not self.home_status["alive"] and not self.home_status["paused"]:
                    self.note(f"{self.home.name} stopped and nobody stopped it on purpose")
            self.reading = memory.read(self.ops)
            self.queue.tick(snap)
            self.last_poll = now

    def run_background(self):
        def loop():
            while not self._stop.is_set():
                try:
                    self.poll()
                except Exception as e:  # never let one bad poll stop the switchboard
                    self.note(f"poll error: {e}")
                self._stop.wait(self.cfg.poll_seconds)

        self._thread = threading.Thread(target=loop, name="switchboard-poll", daemon=True)
        self._thread.start()

    def shutdown(self):
        self._stop.set()

    # ---- who holds the GPU
    def holder(self) -> dict:
        """{"who", "color", "text"}: green home program, amber lent, red something stopped unexpectedly, grey free."""
        q = self.queue.s
        if self.home:
            st = self.home_status or {}
            if not st:
                base = {"who": "unknown", "color": "grey", "text": "Checking..."}
            elif st.get("lent"):
                until = time.strftime("%H:%M", time.localtime(st.get("until") or 0))
                who = (st.get("who") or "another program").removeprefix("Switchboard: ")
                if q.current and q.phase == "asking":
                    text = f"Waiting for {self.home.name} to free the GPU for {q.current.name}"
                else:
                    text = f"GPU lent to {who} until {until}"
                base = {"who": who, "color": "amber", "text": text}
            elif st.get("alive"):
                base = {"who": self.home.name, "color": "green", "text": f"{self.home.name} holds the GPU"}
            elif st.get("paused"):
                cur = q.current.name if q.current else ""
                base = {"who": cur or "nobody", "color": "amber" if cur else "grey",
                        "text": (f"{cur} has the GPU ({self.home.name} stopped)" if cur else f"GPU free: {self.home.name} stopped on purpose")}
            else:
                base = {"who": "nobody", "color": "red",
                        "text": f"{self.home.name} isn't running and nobody stopped it"}
        else:
            cur = q.current.name if q.current and q.phase == "running" else ""
            base = {"who": cur or "nobody", "color": "amber" if cur else "green",
                    "text": f"{cur} has the GPU" if cur else "GPU free"}
        if self.fell_over and base["color"] != "red":
            names = ", ".join(self.programs[k].name for k in self.fell_over if k in self.programs)
            base = dict(base, color="red", text=base["text"] + f". Stopped unexpectedly: {names}")
        return base

    def gpu_lock_reason(self) -> str | None:
        """A reason string if GPU actions are locked right now, else None.

        Locked while someone other than Switchboard has borrowed the home program's GPU, and while any program named
        in lock_while_running (e.g. a nightly job that grabs the GPU on its own) is running."""
        st = self.home_status or {}
        if self.home and st.get("lent") and not is_ours(st.get("who")):
            who = st.get("who") or "another program"
            return f"Switchboard waits while {who} has the GPU"
        for name in self.cfg.lock_while_running:
            if self.status.get(str(name).strip().lower()) == "on":
                return f"Switchboard waits while {name} is running"
        return None

    # ---- actions (all return a short sentence for the user)
    def start(self, name: str, force: bool = False) -> str:
        with self.lock:
            p = self._prog(name)
            if p is None:
                notes = self.home.start(force=force)
                self.note(f"{self.home.name}: " + "; ".join(notes))
                return f"Starting {self.home.name}: " + "; ".join(notes)
            if p.uses_gpu:
                reason = self.gpu_lock_reason()
                if reason:
                    raise ValueError(reason)
            self.fell_over.pop(p.key, None)
            said = self.control.start(p)
            self.note(said)
            return said

    def stop(self, name: str) -> str:
        with self.lock:
            p = self._prog(name)
            if p is None:
                notes = self.home.full_stop()
                self.note(f"{self.home.name} full stop: " + "; ".join(notes))
                return f"Stopped {self.home.name}: " + "; ".join(notes)
            cur = self.queue.s.current
            if cur and cur.key == p.key:
                return self.queue.give_back() + f" ({p.name} was the GPU job)"
            self.expected_stop[p.key] = self.clock()
            self.fell_over.pop(p.key, None)
            said = self.control.stop(p)
            self.note(f"{p.name}: {said}")
            return f"{p.name}: {said}"

    def ack(self) -> str:
        with self.lock:
            n = len(self.fell_over)
            self.fell_over.clear()
            return f"cleared {n} warning(s)"

    def enqueue(self, name: str, run_for: str | None = None, front: bool = False) -> str:
        with self.lock:
            reason = self.gpu_lock_reason()
            if reason:
                raise ValueError(reason)
            p = self._prog(name)
            if p is None:
                raise ValueError(f"{self.home.name} holds the GPU by default; drop the cable on it (give-back) to end a break")
            rf = "default" if run_for in (None, "") else parse_run_for(run_for)
            job = self.queue.add(p.key, rf, front=front)
            if self.queue.s.paused and front:
                self.queue.resume()
            return f"queued {job.describe()}" + (f"; {job.note}" if job.note else "") + \
                (". The queue is paused; resume it to run" if self.queue.s.paused else "")

    def dequeue(self, ident: str) -> str:
        with self.lock:
            return f"took {self.queue.remove(ident).name} out of the queue"

    def run_next(self, ident: str) -> str:
        with self.lock:
            return f"{self.queue.run_next(ident).name} runs next"

    def give_back(self) -> str:
        with self.lock:
            said = self.queue.give_back()
            if self.home:
                self.home_status = self.home.status()
            return said

    def resume(self) -> str:
        with self.lock:
            reason = self.gpu_lock_reason()
            if reason:
                raise ValueError(reason)
            self.queue.resume()
            return "queue resumed"

    def free_gpu(self) -> str:
        """Unloads Ollama's models now. It never stops the home program: use the queue for that."""
        with self.lock:
            if not self.ollama:
                return "Ollama is turned off in config.toml"
            gone = self.ollama.unload_all()
            self.note(f"unloaded Ollama models: {', '.join(gone) or 'none were loaded'}")
            return f"unloaded {len(gone)} Ollama model(s)" + (f": {', '.join(gone)}" if gone else "")

    def give_gpu_to(self, name: str) -> str:
        """The cable dropped on a jack: that program goes to the front of the queue."""
        if self._is_home(name):
            return self.give_back()
        with self.lock:
            reason = self.gpu_lock_reason()
            if reason:
                raise ValueError(reason)
            p = self._prog(name)
            cur = self.queue.s.current
            if cur and cur.key == p.key:
                return f"{p.name} already has the GPU"
            if any(j.key == p.key for j in self.queue.s.jobs):
                self.queue.run_next(p.key)
                self.queue.resume()
                return f"{p.name} runs next"
            said = self.enqueue(p.name, front=True)
            self.queue.resume()
            return said

    # ---- the whole picture, for every screen
    def view(self) -> dict:
        with self.lock:
            rows = []
            if self.home:
                st = self.home_status or {}
                if st.get("lent"):
                    s = "lent"
                elif st.get("alive"):
                    s = "on"
                elif st.get("paused"):
                    s = "off"
                else:
                    s = "trouble" if st else "unknown"
                rows.append({"name": self.home.name, "key": HOME_KEY, "status": s, "gpu": "heavy", "port": self.home.port,
                             "queueable": False, "fell_over": s == "trouble"})
            for key, p in self.programs.items():
                rows.append({"name": p.name, "key": key, "status": self.status.get(key, "unknown"), "gpu": p.gpu,
                             "port": p.port, "queueable": p.uses_gpu, "fell_over": key in self.fell_over,
                             "run_for": p.run_for})
            lock_reason = self.gpu_lock_reason() or ""
            return {
                "holder": self.holder(),
                "locked": bool(lock_reason),
                "lock_reason": lock_reason,
                "programs": rows,
                "queue": self.queue.view(),
                "memory": self.reading.as_dict(),
                "home": self.home_status,
                "events": list(self.events)[:20],
                "problems": self.problems,
                "time": self.clock(),
            }

    # ---- state file
    def _load_state(self) -> dict:
        try:
            return json.loads(Path(self.cfg.state_file).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}

    def _save_state(self, queue_data: dict):
        text = json.dumps({"queue": queue_data}, indent=1)
        if text == getattr(self, "_last_saved", None):
            return
        path = Path(self.cfg.state_file)
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            tmp = path.with_suffix(".tmp")
            tmp.write_text(text, encoding="utf-8")
            os.replace(tmp, path)
            self._last_saved = text
        except OSError:
            pass
