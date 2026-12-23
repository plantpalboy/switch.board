"""Drop-in GPU lending for your own long-running GPU app, so it can be Switchboard's home program.

Copy this file into your app. Then:

  1. Make one GpuLend and tell it how to free and refill the GPU:

         lend = GpuLend(free_gpu=unload_my_models, reload_gpu=load_my_models)

  2. In your main loop, before starting GPU work, check:

         if lend.is_lent():
             lend.make_ready()      # finishes freeing the GPU once, then reports ready
             time.sleep(1)
             continue

  3. Answer GET and POST on /api/gpu-lend with lend.view() and lend.handle(body).
     serve() below does that with only the standard library, on 127.0.0.1.

A lend always runs out by itself (minutes from the last request), so if Switchboard crashes your app gets the GPU
back on its own. See LEND_API.md in the Switchboard repo for the protocol.
"""
from __future__ import annotations

import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

MAX_MINUTES = 60        # longest single request
COOLDOWN_MIN = 10       # your app keeps the GPU at least this long between lends


class GpuLend:
    def __init__(self, free_gpu=None, reload_gpu=None, clock=time.time, max_minutes=MAX_MINUTES,
                 cooldown_min=COOLDOWN_MIN):
        self.free_gpu = free_gpu or (lambda: None)
        self.reload_gpu = reload_gpu or (lambda: None)
        self.clock = clock
        self.max_minutes = max_minutes
        self.cooldown = cooldown_min * 60
        self.lock = threading.Lock()
        self.who = ""
        self.until = 0.0
        self.ready = False
        self.last_end = 0.0
        self.why_not_ready = ""

    # ---- for your app's main loop
    def is_lent(self) -> bool:
        with self.lock:
            if self.until and self.clock() >= self.until:
                self._end_locked()
            return bool(self.until)

    def make_ready(self):
        """Call when is_lent() is true and your app is between jobs. Frees the GPU once, then says ready."""
        with self.lock:
            if not self.until or self.ready:
                return
            self.why_not_ready = "freeing the GPU"
        self.free_gpu()
        with self.lock:
            if self.until:
                self.ready, self.why_not_ready = True, ""

    def set_busy(self, why: str):
        """Optional: tell Switchboard why you're not ready yet, e.g. 'finishing a picture'."""
        with self.lock:
            self.why_not_ready = why

    # ---- for your web server
    def view(self) -> dict:
        with self.lock:
            if self.until and self.clock() >= self.until:
                self._end_locked()
            lent = bool(self.until)
            return {"lent": lent, "ready": lent and self.ready, "who": self.who if lent else "",
                    "until": self.until if lent else 0,
                    "why_not_ready": "" if (lent and self.ready) else (self.why_not_ready if lent else "")}

    def handle(self, body: dict):
        """Returns (status, json). {"on": true, "who", "minutes"} starts or renews; {"on": false} ends."""
        if not isinstance(body, dict):
            return 400, {"error": "expected a JSON object"}
        now = self.clock()
        with self.lock:
            if body.get("on"):
                try:
                    minutes = float(body.get("minutes", 10))
                except (TypeError, ValueError):
                    return 400, {"error": "minutes must be a number"}
                minutes = max(1.0, min(minutes, self.max_minutes))
                if not self.until:
                    if self.last_end and now - self.last_end < self.cooldown:
                        return 409, {"error": "cooling down; try again in a few minutes"}
                    self.who, self.ready = str(body.get("who", ""))[:40], False
                    self.why_not_ready = "waiting for the app to pause"
                self.until = now + minutes * 60
            elif self.until:
                self._end_locked()
        return 200, self.view()

    def _end_locked(self):
        was_ready = self.ready
        self.who, self.until, self.ready, self.why_not_ready = "", 0.0, False, ""
        self.last_end = self.clock()
        if was_ready:
            threading.Thread(target=self.reload_gpu, daemon=True).start()


def serve(lend: GpuLend, port: int = 8421, path: str = "/api/gpu-lend"):
    """A tiny standard-library server for the lend API, on this PC only. Returns the server (call shutdown())."""

    class Handler(BaseHTTPRequestHandler):
        def _send(self, status, data):
            raw = json.dumps(data).encode()
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def do_GET(self):
            if self.path != path:
                return self._send(404, {"error": "not found"})
            self._send(200, lend.view())

        def do_POST(self):
            if self.path != path:
                return self._send(404, {"error": "not found"})
            try:
                body = json.loads(self.rfile.read(int(self.headers.get("Content-Length") or 0)) or b"{}")
            except ValueError:
                return self._send(400, {"error": "bad JSON"})
            self._send(*lend.handle(body))

        def log_message(self, *a):
            pass

    httpd = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    return httpd


if __name__ == "__main__":
    # Try it:  python gpu_lend.py   then point Switchboard's [home] at http://127.0.0.1:8421
    lend = GpuLend(free_gpu=lambda: print("freeing GPU"), reload_gpu=lambda: print("reloading GPU"))
    serve(lend)
    print("lend API on http://127.0.0.1:8421/api/gpu-lend  (Ctrl+C to quit)")
    try:
        while True:
            if lend.is_lent():
                lend.make_ready()
            time.sleep(1)
    except KeyboardInterrupt:
        pass
