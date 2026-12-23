"""The small web server: the `switchboard` command's API on 127.0.0.1, and the phone page on the home network.

Who may talk to it:
  * only addresses on this PC, the home network or a VPN range you allow (allowed_networks), never the internet;
  * only when the Host header names this PC (stops a web page elsewhere pointing its own name here);
  * changes need the X-Switchboard: 1 header, which other websites' pages can't send, so a page you visit
    can't press buttons here.
"""
from __future__ import annotations

import ipaddress
import json
import re
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from importlib import resources

MAX_BODY = 10_000


def _nets(cidrs):
    out = []
    for c in cidrs:
        try:
            out.append(ipaddress.ip_network(c, strict=False))
        except ValueError:
            pass
    return out


def client_ok(addr: str, nets, phone_page: bool) -> bool:
    try:
        ip = ipaddress.ip_address(addr.split("%", 1)[0])
    except ValueError:
        return False
    if ip.version == 6 and ip.ipv4_mapped:
        ip = ip.ipv4_mapped
    if ip.is_loopback:
        return True
    return phone_page and any(ip in n for n in nets)


def host_ok(host: str | None, port: int, nets, names=()) -> bool:
    m = re.fullmatch(r"(\[[0-9a-f:.]+\]|[a-z0-9.-]+)(?::(\d{1,5}))?", (host or "").strip().lower())
    if not m or m.group(2) is None or int(m.group(2)) != port:
        return False
    name = m.group(1).strip("[]").rstrip(".")
    if name == "localhost" or name in {n.lower() for n in names} or name.endswith(".ts.net"):
        return True
    try:
        ip = ipaddress.ip_address(name)
    except ValueError:
        return False
    return ip.is_loopback or any(ip in n for n in nets)


def phone_page_html() -> bytes:
    return resources.files("switchboard").joinpath("web/phone.html").read_bytes()


def make_handler(engine):
    scfg = engine.cfg.server
    nets = _nets(scfg.allowed_networks)

    class Handler(BaseHTTPRequestHandler):
        server_version = "Switchboard"

        def log_message(self, *args):  # quiet: the tray app has no console
            pass

        def _send(self, code: int, body: bytes, ctype="application/json"):
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("X-Frame-Options", "DENY")
            self.end_headers()
            self.wfile.write(body)

        def _json(self, code: int, obj):
            self._send(code, json.dumps(obj).encode())

        def _gate(self) -> bool:
            if not client_ok(self.client_address[0], nets, scfg.phone_page):
                self._send(403, b"not allowed from this address", "text/plain")
                return False
            if not host_ok(self.headers.get("Host"), self.server.server_address[1], nets, scfg.allowed_hostnames):
                self._send(403, b"open Switchboard by this PC's address and port", "text/plain")
                return False
            return True

        def do_GET(self):
            if not self._gate():
                return
            path = self.path.split("?", 1)[0]
            if path in ("/", "/index.html"):
                return self._send(200, phone_page_html(), "text/html; charset=utf-8")
            if path == "/api/status":
                return self._json(200, engine.view())
            if path == "/api/names":
                return self._json(200, {"names": engine.names()})
            return self._send(404, b"{}")

        def do_POST(self):
            if not self._gate():
                return
            if self.headers.get("X-Switchboard") != "1":
                return self._send(403, b'{"ok": false, "error": "missing X-Switchboard header"}')
            try:
                n = int(self.headers.get("Content-Length") or 0)
            except ValueError:
                n = -1
            if n < 0 or n > MAX_BODY:
                return self._json(400, {"ok": False, "error": "body too big"})
            try:
                body = json.loads(self.rfile.read(n) or b"{}")
                if not isinstance(body, dict):
                    raise ValueError
            except ValueError:
                return self._json(400, {"ok": False, "error": "JSON object expected"})
            path = self.path.split("?", 1)[0]
            name = str(body.get("name", ""))
            ident = str(body.get("id", body.get("name", "")))
            actions = {
                "/api/start": lambda: engine.start(name, force=bool(body.get("force"))),
                "/api/stop": lambda: engine.stop(name),
                "/api/queue": lambda: engine.enqueue(name, body.get("run_for"), front=bool(body.get("front"))),
                "/api/queue/remove": lambda: engine.dequeue(ident),
                "/api/queue/next": lambda: engine.run_next(ident),
                "/api/queue/resume": engine.resume,
                "/api/give-back": engine.give_back,
                "/api/give": lambda: engine.give_gpu_to(name),
                "/api/free-gpu": engine.free_gpu,
                "/api/ack": engine.ack,
                "/api/reload": lambda: (engine.reload_programs(), f"{len(engine.programs)} programs loaded")[1],
            }
            fn = actions.get(path)
            if fn is None:
                return self._json(404, {"ok": False, "error": "no such action"})
            try:
                msg = fn()
            except (KeyError, ValueError, RuntimeError) as e:
                text = e.args[0] if e.args else str(e)
                return self._json(400, {"ok": False, "error": str(text)})
            except Exception as e:  # a Windows command failing, for example
                return self._json(500, {"ok": False, "error": f"{type(e).__name__}: {e}"})
            return self._json(200, {"ok": True, "message": msg})

    return Handler


def serve(engine, host: str | None = None, port: int | None = None):
    """Starts the server on a background thread and returns it."""
    scfg = engine.cfg.server
    host = host if host is not None else (scfg.listen if scfg.phone_page else "127.0.0.1")
    httpd = ThreadingHTTPServer((host, port if port is not None else scfg.port), make_handler(engine))
    httpd.daemon_threads = True
    threading.Thread(target=httpd.serve_forever, name="switchboard-http", daemon=True).start()
    return httpd
