"""The tray icon and its menu (pystray). Colour: green the home program holds the GPU (or the GPU is free), amber lent, red stopped unexpectedly."""
from __future__ import annotations

import threading
import webbrowser

from .icon import make_icon

STATUS_MARK = {"on": "●", "lent": "◐", "starting": "◌", "trouble": "✖", "off": "○", "unknown": "·"}


class Tray:
    def __init__(self, engine, open_panel, quit_app):
        import pystray  # imported here so the rest of Switchboard (and its tests) never needs a desktop

        self.pystray = pystray
        self.engine = engine
        self.open_panel = open_panel
        self.quit_app = quit_app
        self._color = None
        self.icon = pystray.Icon("switchboard", make_icon("grey"), "Switchboard", menu=pystray.Menu(self._items))
        self._stop = threading.Event()

    # ---- menu
    def _do(self, fn, *args):
        def run(icon=None, item=None):
            def work():
                try:
                    msg = fn(*args)
                except Exception as e:
                    msg = f"Couldn't do that: {e}"
                try:
                    self.icon.notify(str(msg)[:250], "Switchboard")
                except Exception:
                    pass
            threading.Thread(target=work, daemon=True).start()
        return run

    def _items(self):
        P, M = self.pystray.MenuItem, self.pystray.Menu
        v = self.engine.view()
        items = [P(v["holder"]["text"][:90], None, enabled=False), M.SEPARATOR,
                 P("Open the patch bay", lambda i, it: self.open_panel(), default=True)]
        port = self.engine.cfg.server.port
        items.append(P("Open the phone page", lambda i, it: webbrowser.open(f"http://127.0.0.1:{port}/")))
        items.append(M.SEPARATOR)
        for row in v["programs"]:
            name = row["name"]
            sub = [P("Start", self._do(self.engine.start, name)),
                   P("Stop" if row["key"] != "home" else "Stop (full stop, pause file first)",
                     self._do(self.engine.stop, name))]
            if row.get("queueable"):
                sub.append(P("Give it the GPU next", self._do(self.engine.give_gpu_to, name)))
                sub.append(P("Queue a GPU turn", self._do(self.engine.enqueue, name)))
            label = f"{STATUS_MARK.get(row['status'], '·')}  {name}" + ("  (stopped unexpectedly)" if row["fell_over"] else "")
            items.append(P(label, M(*sub)))
        items.append(M.SEPARATOR)
        q = v["queue"]
        if q.get("current"):
            items.append(P(f"Now: {q['current']['name']}", None, enabled=False))
        for j in q.get("waiting") or []:
            items.append(P(f"Next: {j['name']} ({j['run_for_text']})",
                           M(P("Run next", self._do(self.engine.run_next, str(j["id"]))),
                             P("Take out of queue", self._do(self.engine.dequeue, str(j["id"]))))))
        if q.get("paused"):
            items.append(P("Resume the queue", self._do(self.engine.resume)))
        items += [P("Give the GPU back", self._do(self.engine.give_back)),
                  P("Unload Ollama models", self._do(self.engine.free_gpu)),
                  P("Clear warnings", self._do(self.engine.ack)),
                  M.SEPARATOR,
                  P("Quit Switchboard", lambda i, it: self.quit_app())]
        return items

    # ---- keeping the icon current
    def _refresh_loop(self):
        while not self._stop.wait(2):
            try:
                h = self.engine.holder()
                if h["color"] != self._color:
                    self._color = h["color"]
                    self.icon.icon = make_icon(h["color"])
                self.icon.title = ("Switchboard: " + h["text"])[:120]
                self.icon.update_menu()
            except Exception:
                pass

    def start(self):
        self.icon.run_detached()
        threading.Thread(target=self._refresh_loop, daemon=True).start()

    def stop(self):
        self._stop.set()
        try:
            self.icon.stop()
        except Exception:
            pass
