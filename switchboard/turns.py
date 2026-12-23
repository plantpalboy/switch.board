"""GPU turn order. Jobs get the GPU one at a time, each for a set time or until its process ends.

With a home program (see home.py), it holds the GPU by default and jobs borrow it: a break is one lend, at most
break_limit_min long. The first waiting job gets the break; a timed job that fits in what's left of it runs straight
after, and anything else waits for the next break, after the home program has had the GPU back for
rest_between_breaks_min. When the queue is empty the lend ends and the home program carries on.

Every step is plain code: no AI decides anything here.
"""
from __future__ import annotations

import itertools
import time
from dataclasses import asdict, dataclass, field

from . import memory
from .durations import format_secs
from .home import is_ours, who_for

RETRY_S = 300          # a held job is tried again after 5 minutes
UNTIL_DONE_GRACE_S = 30  # a just-started job isn't called finished until this has passed
SLACK_S = 60           # a timed job only joins a running break if it fits with this to spare


@dataclass
class Job:
    id: int
    key: str
    name: str
    run_for: float | None
    added_at: float
    started_at: float | None = None
    note: str = ""

    def describe(self) -> str:
        return f"{self.name} ({format_secs(self.run_for)})"


@dataclass
class Finished:
    name: str
    started_at: float
    ended_at: float
    reason: str


@dataclass
class QueueState:
    phase: str = "idle"          # idle, asking (waiting for the home program to say ready), running
    jobs: list = field(default_factory=list)
    current: Job | None = None
    break_started: float | None = None
    break_ends: float | None = None
    last_break_end: float | None = None
    last_renew: float = 0.0
    ask_started: float = 0.0
    retry_after: float = 0.0
    paused: bool = False
    message: str = ""
    history: list = field(default_factory=list)


class TurnQueue:
    def __init__(self, programs: dict, control, home, ollama, ops, cfg, clock=time.time, log=print, save=None,
                 lock_reason=None):
        self.programs = programs      # key -> Program
        self.control = control
        self.home = home            # HomeUnit or None
        self.ollama = ollama          # Ollama or None
        self.ops = ops
        self.cfg = cfg                # full Config
        self.clock = clock
        self.log = log
        self.save = save or (lambda data: None)
        self.lock_reason = lock_reason
        self.s = QueueState()
        self._ids = itertools.count(1)

    # ---- settings shortcuts
    @property
    def sc(self):
        return self.cfg.home

    @property
    def _hn(self) -> str:
        return self.home.name if self.home is not None else "the home program"

    @property
    def use_home(self) -> bool:
        return self.home is not None and self.sc.enabled

    # ---- changes from the user
    def add(self, key: str, run_for: float | None = "default", front: bool = False) -> Job:
        prog = self.programs.get(key.lower())
        if prog is None:
            raise KeyError(f"no program called '{key}'")
        if not prog.uses_gpu:
            raise ValueError(f"{prog.name} doesn't use the GPU; start it directly instead of queueing it")
        if any(j.key == prog.key for j in self.s.jobs) or (self.s.current and self.s.current.key == prog.key):
            raise ValueError(f"{prog.name} is already in the queue")
        rf = prog.run_for if run_for == "default" else run_for
        limit = self.sc.break_limit_min * 60
        note = ""
        if rf is not None and rf > limit:
            note = f"shortened to {format_secs(limit)}, the longest GPU break"
            rf = limit
        job = Job(next(self._ids), prog.key, prog.name, rf, self.clock(), note=note)
        if front:
            self.s.jobs.insert(0, job)
        else:
            self.s.jobs.append(job)
        self.log(f"queued {job.describe()}" + (f" ({note})" if note else ""))
        self._persist()
        return job

    def remove(self, ident) -> Job:
        job = self._find(ident)
        self.s.jobs.remove(job)
        self.log(f"took {job.name} out of the queue")
        self._persist()
        return job

    def run_next(self, ident) -> Job:
        job = self._find(ident)
        self.s.jobs.remove(job)
        self.s.jobs.insert(0, job)
        self.log(f"{job.name} runs next")
        self._persist()
        return job

    def pause(self):
        self.s.paused = True
        self._persist()

    def resume(self):
        self.s.paused = False
        self.s.retry_after = 0
        self._persist()

    def give_back(self, snap=None) -> str:
        """Ends the break now: the running job is stopped, the home program gets the GPU, and the queue waits until resumed."""
        said = []
        if self.s.current is not None:
            job = self.s.current
            if self.s.phase == "running":
                self.control.stop(self.programs[job.key], snap)
                self._finish(job, "given back")
                said.append(f"stopped {job.name}")
            else:
                self.s.jobs.insert(0, job)  # it never started, so it keeps its place
                self.s.current = None
        if self.s.break_started is not None:
            self._end_break()
            said.append(f"{self._hn} has the GPU back")
        self.s.paused = True
        self.s.message = "Queue paused; resume it to carry on"
        self._persist()
        return "; ".join(said) or "queue paused"

    def _find(self, ident) -> Job:
        for j in self.s.jobs:
            if str(j.id) == str(ident) or j.key == str(ident).lower():
                return j
        raise KeyError(f"no waiting job '{ident}'")

    # ---- the clock
    def tick(self, snap) -> None:
        now = self.clock()
        try:
            if self.s.phase == "running":
                self._tick_running(snap, now)
            elif self.s.phase == "asking":
                self._tick_asking(snap, now)
            else:
                self._tick_idle(snap, now)
        finally:
            self._persist()

    def _tick_idle(self, snap, now):
        if self.s.paused or not self.s.jobs:
            if not self.s.jobs and not self.s.paused:
                self.s.message = ""
            return
        if self.lock_reason:
            reason = self.lock_reason()
            if reason:
                self.s.message = reason
                return
        if now < self.s.retry_after:
            return
        job = self.s.jobs[0]
        prog = self.programs.get(job.key)
        if prog is None:  # its join file went away
            self.s.jobs.pop(0)
            self.log(f"dropped {job.name} from the queue: its join file is gone")
            return
        if not self.use_home:
            self.s.jobs.pop(0)
            self._start_job(job, snap, now, in_break=False)
            return
        st = self.home.status()
        if not st["alive"]:
            if st["paused"]:  # stopped on purpose, so the GPU is already free
                self.s.jobs.pop(0)
                self._start_job(job, snap, now, in_break=False)
            else:
                self.s.message = f"{self._hn} isn't answering, so the queue waits"
            return
        if st["lent"]:
            if not is_ours(st["who"]):
                self.s.message = f"GPU is lent to {st['who'] or 'another program'}; the queue waits for it to come back"
                return
            # A lend of ours with nothing running: left over from before a restart. End it and let the home program rest.
            self.home.lend_off()
            self.s.last_break_end = now
            self.log("ended a leftover GPU break from before Switchboard restarted")
        rest = self.sc.rest_between_breaks_min * 60
        if self.s.last_break_end and now - self.s.last_break_end < rest:
            left = rest - (now - self.s.last_break_end)
            self.s.message = f"{self._hn} keeps the GPU for {format_secs(left)} more before the next break"
            return
        # RAM often doesn't come back when the GPU is lent (apps keep models in RAM), so check it before asking.
        reading = memory.read(self.ops)
        ok, why = memory.check_fit(memory.Reading(ram_total=reading.ram_total, ram_free=reading.ram_free), _ram_only(prog),
                                   self.cfg.memory)
        if not ok and not (self.ollama and self.ollama.loaded()):
            self._hold(job, why, now)
            return
        ok, why = self.home.lend_on(who_for(job.name), self.sc.lend_step_min)
        if not ok:
            self._hold(job, why, now)
            return
        self.s.jobs.pop(0)
        self.s.current = job
        self.s.phase = "asking"
        self.s.break_started = now
        self.s.break_ends = now + self.sc.break_limit_min * 60
        self.s.ask_started = now
        self.s.last_renew = now
        self.s.message = f"Asked {self._hn} for the GPU for {job.name}; waiting for it to say ready"
        self.log(f"asked {self._hn} for a GPU break for {job.name}")

    def _tick_asking(self, snap, now):
        job = self.s.current
        view = self.home.lend_view()
        if view and view.get("lent") and view.get("ready"):
            if not self._start_job(job, snap, now, in_break=True):
                self._end_break()
            return
        if view is not None and not view.get("lent"):
            self._back_to_queue(job, f"the lend ended before {self._hn} was ready", now)
            return
        if now - self.s.ask_started > self.sc.ready_timeout_min * 60:
            why = (view or {}).get("why_not_ready") or "no answer"
            self._back_to_queue(job, f"{self._hn} didn't say ready in {self.sc.ready_timeout_min:g} minutes ({why})", now)
            return
        self._renew(now)

    def _tick_running(self, snap, now):
        job = self.s.current
        prog = self.programs.get(job.key)
        elapsed = now - (job.started_at or now)
        reason = None
        if prog is None:
            reason = "its join file is gone"
        elif job.run_for is not None and elapsed >= job.run_for:
            reason = "time up"
        elif job.run_for is None and elapsed >= UNTIL_DONE_GRACE_S and not self.control.running(prog, snap):
            reason = "finished"
        elif self.s.break_ends is not None and now >= self.s.break_ends:
            reason = f"reached the {self.sc.break_limit_min:g}-minute break limit"
        if reason is None:
            self._renew(now)
            return
        if reason != "finished" and prog is not None:
            self.control.stop(prog, snap)
        self._finish(job, reason)
        nxt = self.s.jobs[0] if self.s.jobs and not self.s.paused else None
        if (nxt and self.s.break_ends is not None and nxt.run_for is not None
                and nxt.run_for + SLACK_S <= self.s.break_ends - now and nxt.key in self.programs):
            self.s.jobs.pop(0)
            if self._start_job(nxt, snap, now, in_break=True):
                return
        if self.s.break_started is not None:
            self._end_break()
        self.s.phase = "idle"

    # ---- steps
    def _start_job(self, job: Job, snap, now, in_break: bool) -> bool:
        prog = self.programs[job.key]
        if self.ollama is not None and prog.extra.get("builtin") != "ollama":
            gone = self.ollama.unload_all()
            if gone:
                self.log(f"unloaded Ollama models: {', '.join(gone)}")
        ok, why = memory.check_fit(memory.read(self.ops), prog, self.cfg.memory)
        if not ok:
            self._back_to_queue(job, why, now, end_break=False)
            return False
        try:
            said = self.control.start(prog)
        except Exception as e:
            self._back_to_queue(job, f"couldn't start {prog.name}: {e}", now, end_break=False)
            return False
        job.started_at = now
        self.s.current = job
        self.s.phase = "running"
        until = f", break ends {time.strftime('%H:%M', time.localtime(self.s.break_ends))}" if in_break else ""
        self.s.message = f"{job.name} has the GPU ({format_secs(job.run_for)}{until})"
        self.log(f"{said}; {job.name} has the GPU")
        return True

    def _renew(self, now):
        if not self.use_home or self.s.break_ends is None:
            return
        if now - self.s.last_renew < self.sc.renew_every_min * 60:
            return
        minutes = min(self.sc.lend_step_min, (self.s.break_ends - now) / 60)
        self.s.last_renew = now
        if minutes < 1:
            return
        ok, why = self.home.lend_on(who_for(self.s.current.name if self.s.current else "queue"), minutes)
        if not ok:
            self.log(f"couldn't renew the GPU break: {why}")

    def _end_break(self):
        if self.use_home and self.s.break_started is not None:
            if not self.home.lend_off():
                self.log(f"couldn't reach {self._hn} to end the break; the lend runs out by itself within "
                         f"{self.sc.lend_step_min:g} minutes")
        self.s.last_break_end = self.clock()
        self.s.break_started = None
        self.s.break_ends = None
        self.s.phase = "idle"
        if not self.s.current:
            self.s.message = f"{self._hn} has the GPU" if not self.s.jobs else self.s.message
        self.log(f"GPU break over; {self._hn} has the GPU back")

    def _finish(self, job: Job, reason: str):
        self.s.history.insert(0, Finished(job.name, job.started_at or self.clock(), self.clock(), reason))
        del self.s.history[20:]
        self.s.current = None
        self.log(f"{job.name} done: {reason}")

    def _hold(self, job: Job, why: str, now):
        job.note = why
        self.s.retry_after = now + RETRY_S
        self.s.message = f"{job.name} is waiting: {why}. Trying again in {format_secs(RETRY_S)}"
        self.log(f"held {job.name}: {why}")

    def _back_to_queue(self, job: Job, why: str, now, end_break: bool = True):
        self.s.current = None
        self.s.jobs.insert(0, job)
        self._hold(job, why, now)
        if end_break:
            self._end_break()
        self.s.phase = "idle"
        self.s.message = f"{job.name} is waiting: {why}. Trying again in {format_secs(RETRY_S)}"

    # ---- saving and showing
    def view(self) -> dict:
        s = self.s
        return {
            "phase": s.phase,
            "paused": s.paused,
            "message": s.message,
            "current": _job_view(s.current, self.clock()) if s.current else None,
            "waiting": [_job_view(j, self.clock()) for j in s.jobs],
            "break_ends": s.break_ends,
            "history": [asdict(h) for h in s.history[:8]],
        }

    def _persist(self):
        s = self.s
        self.save({"jobs": [asdict(j) for j in s.jobs], "paused": s.paused, "last_break_end": s.last_break_end,
                   "current": asdict(s.current) if s.current else None, "history": [asdict(h) for h in s.history]})

    def restore(self, data: dict):
        if not isinstance(data, dict):
            return
        top = 0
        for j in data.get("jobs") or []:
            try:
                job = Job(**{k: j[k] for k in ("id", "key", "name", "run_for", "added_at")}, note=j.get("note", ""))
            except (KeyError, TypeError):
                continue
            if job.key in self.programs:
                self.s.jobs.append(job)
                top = max(top, job.id)
        cur = data.get("current")
        if isinstance(cur, dict) and cur.get("name"):
            self.s.message = (f"Switchboard restarted while {cur['name']} had the GPU; it may still be running. "
                              "The home program takes the GPU back when the lend runs out.")
            top = max(top, int(cur.get("id") or 0))
        self.s.paused = bool(data.get("paused"))
        self.s.last_break_end = data.get("last_break_end")
        for h in data.get("history") or []:
            try:
                self.s.history.append(Finished(**h))
            except TypeError:
                pass
        self._ids = itertools.count(top + 1)


def _job_view(j: Job, now: float) -> dict:
    d = asdict(j)
    d["run_for_text"] = format_secs(j.run_for)
    if j.started_at:
        d["elapsed"] = now - j.started_at
        if j.run_for is not None:
            d["left"] = max(0.0, j.run_for - (now - j.started_at))
    return d


def _ram_only(prog):
    """A copy of the program that only asks the RAM question (GPU memory is checked once the card has been emptied)."""
    import copy
    p = copy.copy(prog)
    p.gpu = "none"
    return p
