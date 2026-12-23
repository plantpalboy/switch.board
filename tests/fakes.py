"""A pretend PC for the tests: tasks, processes, ports, HTTP and memory, all in dictionaries."""
from switchboard.ops import Proc, matches


class Clock:
    def __init__(self, t=1_000_000.0):
        self.t = t

    def __call__(self):
        return self.t

    def advance(self, secs):
        self.t += secs


class FakeHome:
    """A home program answering the lend API (see LEND_API.md)."""

    def __init__(self, clock):
        self.clock = clock
        self.lend = None
        self.ready_after = 0.0
        self.refuse = None
        self.calls = []

    def view(self):
        lent = bool(self.lend and self.lend["until"] > self.clock())
        ready = lent and self.clock() >= self.lend["since"] + self.ready_after
        return {"lent": lent, "ready": ready, "who": self.lend["who"] if lent else "",
                "until": self.lend["until"] if lent else 0, "why_not_ready": "" if ready else "finishing a picture"}

    def post(self, body):
        self.calls.append(body)
        if body.get("on"):
            if self.refuse:
                return 409, {"error": self.refuse}
            now = self.clock()
            if not (self.lend and self.lend["until"] > now):
                self.lend = {"who": body.get("who"), "since": now}
            self.lend["until"] = now + float(body.get("minutes", 10)) * 60
        else:
            self.lend = None
        return 200, self.view()


class FakeOps:
    def __init__(self, clock=None):
        self.clock = clock or Clock()
        self.tasks = {}            # name lower -> status
        self.procs = []            # Proc
        self.ports = set()
        self.ram_free, self.ram_total = 20.0, 32.0
        self.vram_free, self.vram_total = 22.0, 24.0
        self.home = FakeHome(self.clock)
        self.ollama_models = []
        self.log = []
        self.next_pid = 5000
        self.http = {}             # url -> (status, data) for extra endpoints

    def task_states(self):
        return dict(self.tasks)

    def run_task(self, name):
        self.log.append(("run_task", name))
        self.tasks[name.lower()] = "Running"

    def end_task(self, name):
        self.log.append(("end_task", name))
        self.tasks[name.lower()] = "Ready"

    def launch(self, command, cwd=None):
        self.next_pid += 1
        self.procs.append(Proc(self.next_pid, "python.exe", command))
        self.log.append(("launch", command))
        return self.next_pid

    def pid_alive(self, pid):
        return any(p.pid == pid for p in self.procs)

    def processes(self):
        return list(self.procs)

    def find(self, pattern):
        return [p for p in self.procs if matches(pattern, p.name, p.cmdline)]

    def kill_tree(self, pids):
        self.log.append(("kill", sorted(pids)))
        self.procs = [p for p in self.procs if p.pid not in pids]

    def run_command(self, command, cwd=None, timeout=60):
        self.log.append(("command", command))
        return 0

    def port_open(self, port, host="127.0.0.1", timeout=0.4):
        return port in self.ports

    def http_json(self, method, url, body=None, headers=None, timeout=5):
        self.log.append((method, url))
        if url.endswith("/api/gpu-lend"):
            if 8421 not in self.ports:
                return 0, None
            if (headers or {}).get("X-Requested-By") != "switchboard":
                return 403, {}
            return (200, self.home.view()) if method == "GET" else self.home.post(body or {})
        if url.endswith("/api/ps"):
            return 200, {"models": [{"model": m} for m in self.ollama_models]}
        if url.endswith("/api/generate"):
            self.ollama_models = [m for m in self.ollama_models if m != body["model"]]
            return 200, {}
        return self.http.get(url, (200, {}))

    def ram(self):
        return self.ram_total, self.ram_free

    def vram(self):
        return self.vram_total, self.vram_free
