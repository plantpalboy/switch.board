"""The `switchboard` command. `switchboard run` starts the tray app; every other command talks to it.

Made so a chat or a script can drive the PC with one line, e.g.  switchboard stop ollama
"""
from __future__ import annotations

import argparse
import json
import sys
import urllib.error
import urllib.request

from . import __version__
from .config import ConfigError, all_programs, load
from .durations import format_secs

EXIT_OK, EXIT_FAIL, EXIT_DOWN = 0, 1, 3


class Client:
    def __init__(self, port: int, timeout: float = 60):
        self.base = f"http://127.0.0.1:{port}"
        self.timeout = timeout

    def _call(self, method, path, body=None):
        data = None if body is None else json.dumps(body).encode()
        req = urllib.request.Request(self.base + path, data=data, method=method,
                                     headers={"X-Switchboard": "1", "Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as r:
                return json.loads(r.read() or b"{}")
        except urllib.error.HTTPError as e:
            try:
                return json.loads(e.read() or b"{}")
            except ValueError:
                return {"ok": False, "error": f"HTTP {e.code}"}

    def get(self, path):
        return self._call("GET", path)

    def post(self, path, body=None):
        return self._call("POST", path, body or {})


def _down(port):
    print(f"Switchboard isn't running (nothing on 127.0.0.1:{port}). Start it with:  switchboard run", file=sys.stderr)
    return EXIT_DOWN


def print_status(v: dict):
    h = v["holder"]
    print(f"GPU: {h['text']}  [{h['color']}]")
    m = v.get("memory") or {}
    if m.get("ram_free_gb") is not None:
        line = f"RAM: {m['ram_free_gb']:.1f} of {m['ram_total_gb']:.0f} GB free"
        if m.get("vram_free_gb") is not None:
            line += f"   GPU memory: {m['vram_free_gb']:.1f} of {m['vram_total_gb']:.0f} GB free"
        print(line)
    q = v["queue"]
    if q.get("message"):
        print(f"Queue: {q['message']}")
    for i, j in enumerate(q.get("waiting") or [], 1):
        print(f"  {i}. [{j['id']}] {j['name']} ({j['run_for_text']})" + (f"  - {j['note']}" if j.get("note") else ""))
    if q.get("paused"):
        print("  (queue paused: switchboard queue resume)")
    print("Programs:")
    width = max([len(p["name"]) for p in v["programs"]] + [4])
    for p in v["programs"]:
        flag = "  ! stopped unexpectedly" if p.get("fell_over") else ""
        gpu = "" if p["gpu"] == "none" else f"  gpu:{p['gpu']}"
        print(f"  {p['name']:<{width}}  {p['status']:<8}{gpu}{flag}")
    for prob in v.get("problems") or []:
        print(f"  problem: {prob}")


def cmd_check(args) -> int:
    try:
        cfg = load(args.config)
    except ConfigError as e:
        print(f"config problem: {e}")
        return EXIT_FAIL
    progs, problems = all_programs(cfg)
    print(f"config: {cfg.path if cfg.path != 'config' else '(none found; using defaults)'}")
    s = cfg.home
    if s.enabled:
        print(f"home program: {s.name} at {s.url}{s.lend_path}, pause file {s.pause_file or '(none)'}, "
              f"breaks up to {s.break_limit_min:g} min")
    for p in progs:
        print(f"  {p.name:<24} start: {p.start.describe():<40} gpu: {p.gpu:<5} turn: {format_secs(p.run_for)}")
    for prob in problems:
        print(f"  problem: {prob}")
    return EXIT_FAIL if problems else EXIT_OK


def cmd_run(args) -> int:
    from .app import run_app
    return run_app(args.config, tray=not args.no_tray, open_panel=args.panel)


def build_parser():
    ap = argparse.ArgumentParser(prog="switchboard", description="Start, stop and share the GPU across background "
                                 "programs. Plain code, no AI.")
    ap.add_argument("--config", help="path to config.toml")
    ap.add_argument("--version", action="version", version=f"switchboard {__version__}")
    sub = ap.add_subparsers(dest="cmd")
    r = sub.add_parser("run", help="start the tray app, the patch bay and the phone page")
    r.add_argument("--no-tray", action="store_true", help="no tray icon (server only, e.g. for testing)")
    r.add_argument("--panel", action="store_true", help="open the patch-bay window straight away")
    st = sub.add_parser("status", help="who has the GPU, the queue and every program")
    st.add_argument("--json", action="store_true")
    sub.add_parser("list", help="program names you can use in other commands")
    s = sub.add_parser("start", help="start a program (or 'home')")
    s.add_argument("name")
    s.add_argument("--force", action="store_true", help="for home: remove a PAUSE file that something else made")
    s = sub.add_parser("stop", help="stop a program ('home' = full stop with the pause file)")
    s.add_argument("name")
    q = sub.add_parser("queue", help="the GPU turn order")
    qs = q.add_subparsers(dest="qcmd")
    qs.add_parser("list")
    a = qs.add_parser("add", help="queue a GPU job")
    a.add_argument("name")
    g = a.add_mutually_exclusive_group()
    g.add_argument("--for", dest="run_for", help="how long its turn lasts, e.g. 30m or 1h")
    g.add_argument("--until-done", action="store_true", help="its turn lasts until its process ends")
    a.add_argument("--next", action="store_true", help="put it at the front")
    for nm, hp in (("remove", "take a waiting job out"), ("next", "move a waiting job to the front")):
        x = qs.add_parser(nm, help=hp)
        x.add_argument("id", help="job number or program name")
    qs.add_parser("resume", help="carry on after give-back")
    gv = sub.add_parser("give", help="give the GPU to a program next (same as dragging the cable)")
    gv.add_argument("name")
    sub.add_parser("give-back", help="end the GPU break now; the home program gets the GPU back and the queue pauses")
    sub.add_parser("free-gpu", help="unload Ollama's models now (never stops the home program)")
    sub.add_parser("ack", help="clear 'stopped unexpectedly' warnings")
    sub.add_parser("reload", help="read the join files again")
    sub.add_parser("check", help="check config.toml and every join file, without the app running")
    return ap


def main(argv=None) -> int:
    ap = build_parser()
    argv = list(sys.argv[1:] if argv is None else argv)
    config = None
    for i, a in enumerate(argv):  # --config may go anywhere, e.g. after the command
        if a == "--config" and i + 1 < len(argv):
            config = argv[i + 1]
            del argv[i:i + 2]
            break
        if a.startswith("--config="):
            config = a.split("=", 1)[1]
            del argv[i]
            break
    args = ap.parse_args(argv)
    args.config = config
    if args.cmd is None:
        ap.print_help()
        return EXIT_OK
    if args.cmd == "check":
        return cmd_check(args)
    if args.cmd == "run":
        return cmd_run(args)
    try:
        cfg = load(args.config)
    except ConfigError as e:
        print(f"config problem: {e}", file=sys.stderr)
        return EXIT_FAIL
    c = Client(cfg.server.port)
    try:
        if args.cmd in ("status", "list"):
            v = c.get("/api/status")
            if args.cmd == "list":
                for p in v["programs"]:
                    print(p["name"])
            elif args.json:
                print(json.dumps(v, indent=1))
            else:
                print_status(v)
            return EXIT_OK
        if args.cmd == "queue" and args.qcmd in (None, "list"):
            q = c.get("/api/status")["queue"]
            cur = q.get("current")
            print(f"Now: {cur['name']} ({cur['run_for_text']})" if cur else "Now: nobody is borrowing the GPU")
            for i, j in enumerate(q["waiting"], 1):
                print(f"  {i}. [{j['id']}] {j['name']} ({j['run_for_text']})")
            if q.get("message"):
                print(q["message"])
            return EXIT_OK
        if args.cmd == "start":
            res = c.post("/api/start", {"name": args.name, "force": args.force})
        elif args.cmd == "stop":
            res = c.post("/api/stop", {"name": args.name})
        elif args.cmd == "queue":
            if args.qcmd == "add":
                rf = "until-done" if args.until_done else args.run_for
                res = c.post("/api/queue", {"name": args.name, "run_for": rf, "front": args.next})
            elif args.qcmd == "remove":
                res = c.post("/api/queue/remove", {"id": args.id})
            elif args.qcmd == "next":
                res = c.post("/api/queue/next", {"id": args.id})
            else:
                res = c.post("/api/queue/resume")
        elif args.cmd == "give":
            res = c.post("/api/give", {"name": args.name})
        else:
            res = c.post("/api/" + args.cmd)
    except (urllib.error.URLError, ConnectionError, TimeoutError, OSError):
        return _down(cfg.server.port)
    if res.get("ok"):
        print(res.get("message", "done"))
        return EXIT_OK
    print(res.get("error", "failed"), file=sys.stderr)
    return EXIT_FAIL


if __name__ == "__main__":
    sys.exit(main())
