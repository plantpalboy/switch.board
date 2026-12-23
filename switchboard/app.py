"""`switchboard run`: the engine, the web server, the tray icon and the patch bay, all in one process."""
from __future__ import annotations

import queue
import sys
import threading

from .config import ConfigError, load
from .engine import Engine
from .ops import SystemOps
from .server import serve


def run_app(config_path=None, tray: bool = True, open_panel: bool = False) -> int:
    try:
        cfg = load(config_path)
    except ConfigError as e:
        print(f"config problem: {e}", file=sys.stderr)
        return 1
    engine = Engine(cfg, SystemOps(cfg.memory.nvidia_smi))
    try:
        httpd = serve(engine)
    except OSError as e:
        print(f"couldn't open port {cfg.server.port} (is Switchboard already running?): {e}", file=sys.stderr)
        return 1
    engine.note(f"Switchboard started; {len(engine.programs)} programs, phone page on port {cfg.server.port}")
    engine.run_background()

    try:
        import tkinter as tk
        root = tk.Tk()
        root.withdraw()
    except Exception:  # no desktop: keep serving the command and the phone page
        root = None

    if root is None:  # no tkinter: the tray icon (if any) and the server still work, without the patch bay
        if tray:
            try:
                from .tray import Tray
                t = Tray(engine, open_panel=lambda: engine.note("the patch bay needs tkinter"),
                         quit_app=lambda: t.stop())
                t.start()
                t._stop.wait()
            except Exception as e:
                print(f"tray icon unavailable ({e}); serving on port {cfg.server.port}, Ctrl+C to stop")
                tray = False
        if not tray:
            try:
                threading.Event().wait()
            except KeyboardInterrupt:
                pass
        engine.shutdown()
        httpd.shutdown()
        return 0

    ui_calls: queue.Queue = queue.Queue()
    state = {"panel": None}

    def open_panel_now():
        from .panel import PatchBay
        if state["panel"] is not None:
            state["panel"].show()
            return

        def closed():
            state["panel"] = None
        state["panel"] = PatchBay(root, engine, on_close=closed)

    def quit_now():
        engine.shutdown()
        if tray_obj:
            tray_obj.stop()
        httpd.shutdown()
        root.quit()

    tray_obj = None
    if tray:
        try:
            from .tray import Tray
            tray_obj = Tray(engine, open_panel=lambda: ui_calls.put(open_panel_now),
                            quit_app=lambda: ui_calls.put(quit_now))
            tray_obj.start()
        except Exception as e:
            engine.note(f"tray icon unavailable: {e}")
            open_panel = True

    def pump():
        while True:
            try:
                fn = ui_calls.get_nowait()
            except queue.Empty:
                break
            fn()
        root.after(150, pump)

    if open_panel or tray_obj is None:
        open_panel_now()
        if tray_obj is None:  # without a tray icon, closing the window quits
            def closed_quits():
                quit_now()
            state["panel"].on_close = closed_quits
    root.after(150, pump)
    try:
        root.mainloop()
    except KeyboardInterrupt:
        quit_now()
    return 0
