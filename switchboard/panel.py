"""The patch-bay window (tkinter, which comes with Python).

A dark technical rack-mount matrix panel with a terminal screen on top. Each program is a machined steel jack with a
status LED; one shielded data-bus GPU cable runs from the GPU socket to whoever holds the card. Drag the cable's plug
onto a jack to give that program the next GPU turn; drop it back on the home program to end the break. Click a jack for Start / Stop.
"""
from __future__ import annotations

import math
import random
import threading
import time
import tkinter as tk
import webbrowser

from . import theme as T

W, H = 1060, 700
SCREEN = (24, 58, W - 24, 318)
FIELD_TOP = 340
SOCKET = (78, 0)  # x; y is set from the jack field
LAMP_COLORS = {
    "on": (T.AMBER, T.AMBER_GLOW),
    "lent": (T.AMBER, T.AMBER_GLOW),
    "starting": (T.AMBER, None),
    "trouble": (T.RED, T.RED_DIM),
    "off": (T.AMBER_DIM, None),
    "unknown": (T.AMBER_DIM, None),
}
HOLDER_TEXT = {"green": T.PHOSPHOR, "amber": T.AMBER, "red": T.RED, "grey": T.PHOSPHOR_DIM}


def _font(family_list, size, weight="normal"):
    return (family_list[0], size, weight)


class PatchBay:
    def __init__(self, root: tk.Misc, engine, on_close=None):
        self.engine = engine
        self.on_close = on_close
        self.win = tk.Toplevel(root)
        self.win.title("Switchboard: patch bay")
        self.win.configure(bg=T.WALNUT_DARK)
        self.win.minsize(W, H)
        self.win.protocol("WM_DELETE_WINDOW", self.close)
        self.c = tk.Canvas(self.win, width=W, height=H, bg=T.WALNUT, highlightthickness=0)
        self.c.pack(fill="both", expand=True)
        self.jacks: dict[str, tuple] = {}   # key -> (x, y, row)
        self.view = None
        self.flash = ""
        self.flash_until = 0.0
        self.drag = None
        self.blink = False
        self._closed = False
        self._draw_static()
        self.c.bind("<ButtonPress-1>", self._press)
        self.c.bind("<B1-Motion>", self._motion)
        self.c.bind("<ButtonRelease-1>", self._release)
        self.refresh()

    # ------------------------------------------------------------------ static chassis, steel and matrix screen
    def _draw_static(self):
        c = self.c
        c.create_rectangle(0, 0, W, H, fill=T.CHASSIS, outline="")
        # subtle precision matrix grid
        step = 28
        for x in range(step, W, step):
            c.create_line(x, 0, x, H, fill=T.CHASSIS_GRID)
        for y in range(step, H, step):
            c.create_line(0, y, W, y, fill=T.CHASSIS_GRID)
        c.create_rectangle(4, 4, W - 4, H - 4, outline=T.CHASSIS_DARK, width=8)
        # anodized steel name plate
        c.create_rectangle(W // 2 - 230, 12, W // 2 + 230, 44, fill=T.STEEL, outline=T.STEEL_LIGHT, width=1)
        c.create_line(W // 2 - 228, 13, W // 2 + 228, 13, fill=T.STEEL_LIGHT)
        c.create_text(W // 2, 28, text="SWITCHBOARD // GPU MATRIX // NODE 01", fill=T.PHOSPHOR,
                      font=_font(T.PLATE, 12, "bold"))
        for x in (W // 2 - 220, W // 2 + 220):
            self._screw(x, 28, 4)
        # matrix terminal screen in a dark bezel
        x0, y0, x1, y1 = SCREEN
        c.create_rectangle(x0 - 10, y0 - 10, x1 + 10, y1 + 10, fill=T.BEZEL, outline=T.STEEL_LIGHT, width=2)
        c.create_rectangle(x0, y0, x1, y1, fill=T.PHOSPHOR_BG, outline=T.PHOSPHOR_DIM, width=2)
        for y in range(y0 + 2, y1, 3):
            c.create_line(x0 + 2, y, x1 - 2, y, fill=T.PHOSPHOR_LINE)
        for sx, sy in ((x0 - 4, y0 - 4), (x1 + 4, y0 - 4), (x0 - 4, y1 + 4), (x1 + 4, y1 + 4)):
            self._screw(sx, sy, 4)
        # lower rail for the control buttons
        c.create_rectangle(16, H - 58, W - 16, H - 14, fill=T.CHASSIS_DARK, outline=T.STEEL_LIGHT, width=1)

    def _screw(self, x, y, r):
        self.c.create_oval(x - r, y - r, x + r, y + r, fill=T.BRASS_LIGHT, outline=T.BRASS_DARK)
        self.c.create_line(x - r + 1, y, x + r - 1, y, fill=T.BRASS_DARK)

    # ------------------------------------------------------------------ refresh
    def refresh(self):
        if self._closed:
            return
        try:
            self.view = self.engine.view()
        except Exception as e:
            self.flash_msg(f"couldn't read state: {e}")
        self.blink = not self.blink
        self._draw_dynamic()
        self.win.after(1000, self.refresh)

    def flash_msg(self, text, secs=8):
        self.flash = text
        self.flash_until = time.time() + secs

    def _draw_dynamic(self):
        c = self.c
        c.delete("dyn")
        if not self.view:
            return
        self._layout_jacks()
        self._draw_screen()
        self._draw_jacks()
        self._draw_buttons()
        self._draw_cable(self.drag.get("pos") if self.drag else None)

    def _layout_jacks(self):
        rows = self.view["programs"]
        n = max(len(rows), 1)
        left, right = 170, W - 30
        cols = max(6, min(10, math.ceil(n / 2) if n > 8 else n))
        rows_needed = math.ceil(n / cols)
        cell_w = (right - left) / cols
        top, bottom = FIELD_TOP + 10, H - 70
        cell_h = min(130, (bottom - top) / max(rows_needed, 1))
        self.jacks = {}
        for i, r in enumerate(rows):
            row, col = divmod(i, cols)
            x = left + cell_w * (col + 0.5)
            y = top + cell_h * row + 42
            self.jacks[r["key"]] = (x, y, r)
        self.socket = (SOCKET[0], top + (rows_needed * cell_h) / 2)

    def _draw_screen(self):
        c, v = self.c, self.view
        x0, y0, x1, y1 = SCREEN
        mono = _font(T.MONO, 11)
        mono_b = _font(T.MONO, 12, "bold")
        h = v["holder"]

        def glow_text(x, y, text, color, font, anchor="nw"):
            c.create_text(x + 1, y + 1, text=text, fill=T.PHOSPHOR_DIM if color == T.PHOSPHOR else T.AMBER_GLOW,
                          font=font, anchor=anchor, tags="dyn")
            c.create_text(x, y, text=text, fill=color, font=font, anchor=anchor, tags="dyn")

        y = y0 + 12
        glow_text(x0 + 14, y, f"GPU ▸ {h['text']}"[:96], HOLDER_TEXT.get(h["color"], T.PHOSPHOR), mono_b)
        y += 26
        m = v.get("memory") or {}
        mid = (x0 + x1) // 2
        y = self._bar(x0 + 14, y, "RAM ", m.get("ram_free_gb"), m.get("ram_total_gb"), mid - 30)
        y = self._bar(x0 + 14, y, "VRAM", m.get("vram_free_gb"), m.get("vram_total_gb"), mid - 30)
        q = v["queue"]
        cur = q.get("current")
        if cur:
            left = f", {int(cur['left'] // 60)}m left" if cur.get("left") is not None else ""
            glow_text(x0 + 14, y, f"NOW  {cur['name']} ({cur['run_for_text']}{left})", T.AMBER, mono)
        else:
            glow_text(x0 + 14, y, f"NOW  {self.engine.home.name} has the GPU" if self.engine.home else "NOW  GPU free", T.PHOSPHOR, mono)
        y += 19
        waiting = q.get("waiting") or []
        for i, j in enumerate(waiting[:5], 1):
            glow_text(x0 + 14, y, f"{i:>2}.  {j['name']:<20} {j['run_for_text']}"[:46], T.PHOSPHOR_MID, mono)
            y += 18
        if not waiting:
            glow_text(x0 + 14, y, "QUEUE  empty", T.PHOSPHOR_DIM, mono)
            y += 18
        if q.get("paused"):
            glow_text(x0 + 14, y, "QUEUE  paused (RESUME below)", T.AMBER, mono)
            y += 18
        msg = self.flash if time.time() < self.flash_until else q.get("message", "")
        if msg:
            c.create_text(x0 + 14, y1 - 12, text=("» " + msg)[:120], fill=T.AMBER if self.flash else T.PHOSPHOR_MID,
                          font=_font(T.MONO, 10), anchor="sw", tags="dyn", width=x1 - x0 - 28)
        # right half: the log
        c.create_line(mid, y0 + 10, mid, y1 - 30, fill=T.PHOSPHOR_DIM, dash=(2, 3), tags="dyn")
        ly = y0 + 12
        glow_text(mid + 14, ly, "LOG", T.PHOSPHOR_MID, mono_b)
        ly += 22
        lines = (v.get("problems") or [])[:2] + v.get("events", [])
        for line in lines[:11]:
            c.create_text(mid + 14, ly, text=line[:62], fill=T.PHOSPHOR_DIM if ly > y0 + 60 else T.PHOSPHOR_MID,
                          font=_font(T.MONO, 9), anchor="nw", tags="dyn")
            ly += 17

    def _bar(self, x, y, label, free, total, right):
        c = self.c
        mono = _font(T.MONO, 11)
        if free is None or not total:
            c.create_text(x, y, text=f"{label} --  (can't read)", fill=T.PHOSPHOR_DIM, font=mono, anchor="nw", tags="dyn")
            return y + 20
        used = max(0.0, min(1.0, 1 - free / total))
        cells = 24
        lit = round(used * cells)
        color = T.RED if free / total < 0.12 else (T.AMBER if free / total < 0.25 else T.PHOSPHOR)
        c.create_text(x, y, text=label, fill=T.PHOSPHOR, font=mono, anchor="nw", tags="dyn")
        bx = x + 52
        for i in range(cells):
            c.create_rectangle(bx + i * 9, y + 3, bx + i * 9 + 7, y + 14, fill=color if i < lit else "#08261a",
                               outline="", tags="dyn")
        c.create_text(bx + cells * 9 + 8, y, text=f"{free:.1f}/{total:.0f} GB free", fill=color, font=mono, anchor="nw",
                      tags="dyn")
        return y + 21

    def _draw_jacks(self):
        c = self.c
        sx, sy = self.socket
        # the GPU socket the cable comes from
        c.create_oval(sx - 34, sy - 34, sx + 34, sy + 34, fill=T.BRASS_DARK, outline=T.ENGRAVE, width=2, tags="dyn")
        c.create_oval(sx - 26, sy - 26, sx + 26, sy + 26, fill=T.BRASS, outline=T.BRASS_LIGHT, width=2, tags="dyn")
        c.create_oval(sx - 11, sy - 11, sx + 11, sy + 11, fill=T.JACK_HOLE, tags="dyn")
        self._plate(sx, sy + 50, "GPU · RTX 3090", 112)
        for key, (x, y, r) in self.jacks.items():
            status = r["status"]
            lamp, glow = LAMP_COLORS.get(status, LAMP_COLORS["unknown"])
            if r.get("fell_over"):
                lamp, glow = T.RED, T.RED_DIM
            if status == "starting" and not self.blink:
                lamp = T.AMBER_DIM
            ly = y - 34
            if glow:
                c.create_oval(x - 14, ly - 14, x + 14, ly + 14, fill=glow, outline="", tags="dyn")
            c.create_oval(x - 8, ly - 8, x + 8, ly + 8, fill=lamp, outline=T.BRASS_DARK, width=2, tags="dyn")
            c.create_oval(x - 4, ly - 5, x - 1, ly - 2, fill="#fff2cc" if glow else T.AMBER_DIM, outline="", tags="dyn")
            c.create_oval(x - 19, y - 19, x + 19, y + 19, fill=T.BRASS, outline=T.BRASS_DARK, width=3, tags="dyn")
            c.create_arc(x - 16, y - 16, x + 16, y + 16, start=40, extent=110, style="arc", outline=T.BRASS_LIGHT,
                         width=2, tags="dyn")
            c.create_oval(x - 8, y - 8, x + 8, y + 8, fill=T.JACK_HOLE, tags="dyn")
            self._plate(x, y + 34, r["name"].upper(), 96)
            word = {"on": "LIVE", "lent": "LENT", "starting": "WARMING", "trouble": "FAULT", "off": "OFF"}.get(status, "?")
            if r.get("gpu") in ("heavy", "light"):
                word += " · GPU"
            c.create_text(x, y + 50, text=word, fill=T.BRASS_LIGHT if status != "off" else T.BRASS_DARK,
                          font=_font(T.PLATE, 8, "bold"), tags="dyn")

    def _plate(self, x, y, text, width):
        c = self.c
        size = 9 if len(text) <= 12 else (8 if len(text) <= 15 else 7)
        c.create_rectangle(x - width / 2, y - 9, x + width / 2, y + 9, fill=T.BRASS, outline=T.BRASS_DARK, tags="dyn")
        c.create_line(x - width / 2 + 2, y - 7, x + width / 2 - 2, y - 7, fill=T.BRASS_LIGHT, tags="dyn")
        c.create_text(x, y + 1, text=text[:18], fill=T.ENGRAVE, font=_font(T.PLATE, size, "bold"), tags="dyn")

    def _holder_key(self):
        v = self.view
        q = v["queue"]
        if q.get("current"):
            return q["current"]["key"]
        st = v.get("home") or {}
        who = (st.get("who") or "").lower()
        if st.get("lent") and who:
            for key, (_, _, r) in self.jacks.items():
                if key != "home" and r["name"].lower() in who:
                    return key
        return "home" if "home" in self.jacks else None

    def _draw_cable(self, end=None):
        c = self.c
        c.delete("cable")
        sx, sy = self.socket
        if end is None:
            key = self._holder_key()
            if key is None or key not in self.jacks:
                end = (sx + 60, sy + 70)  # lying loose: nobody holds it
            else:
                x, y, _ = self.jacks[key]
                end = (x, y)
        ex, ey = end
        dist = math.hypot(ex - sx, ey - sy)
        sag = 40 + dist * 0.25
        pts = []
        for i in range(21):
            t = i / 20
            px = sx + (ex - sx) * t
            py = sy + (ey - sy) * t + sag * math.sin(math.pi * t)
            pts += [px, py]
        c.create_line(*pts, fill="#1a0a06", width=13, smooth=True, capstyle="round", tags=("dyn", "cable"))
        c.create_line(*pts, fill=T.CABLE, width=10, smooth=True, capstyle="round", tags=("dyn", "cable"))
        c.create_line(*pts, fill=T.CABLE_WEAVE, width=2, smooth=True, dash=(3, 5), tags=("dyn", "cable"))
        # the plug: a brass sleeve pointing along the last bit of cable
        ax, ay = pts[-4], pts[-3]
        ang = math.atan2(ey - ay, ex - ax)
        bx, by = ex - 22 * math.cos(ang), ey - 22 * math.sin(ang)
        c.create_line(bx, by, ex, ey, fill=T.BRASS_DARK, width=14, capstyle="round", tags=("dyn", "cable"))
        c.create_line(bx, by, ex, ey, fill=T.BRASS, width=10, capstyle="round", tags=("dyn", "cable"))
        c.create_oval(ex - 5, ey - 5, ex + 5, ey + 5, fill=T.BRASS_LIGHT, outline=T.BRASS_DARK, tags=("dyn", "cable"))
        self.plug = (ex, ey)

    def _draw_buttons(self):
        c = self.c
        self.buttons = []
        labels = [("GIVE BACK GPU", self.engine.give_back), ("RESUME QUEUE", self.engine.resume),
                  ("UNLOAD OLLAMA", self.engine.free_gpu), ("CLEAR WARNINGS", self.engine.ack),
                  ("PHONE PAGE", self._open_phone)]
        n = len(labels)
        x = 30
        bw = (W - 60 - (n - 1) * 12) / n
        for text, fn in labels:
            x0, y0, x1, y1 = x, H - 50, x + bw, H - 22
            c.create_rectangle(x0, y0, x1, y1, fill=T.BRASS, outline=T.BRASS_DARK, width=2, tags="dyn")
            c.create_line(x0 + 2, y0 + 2, x1 - 2, y0 + 2, fill=T.BRASS_LIGHT, tags="dyn")
            c.create_text((x0 + x1) / 2, (y0 + y1) / 2 + 1, text=text, fill=T.ENGRAVE, font=_font(T.PLATE, 10, "bold"),
                          tags="dyn")
            self.buttons.append(((x0, y0, x1, y1), fn))
            x += bw + 12

    # ------------------------------------------------------------------ input
    def _jack_at(self, x, y, reach=30):
        best, bd = None, reach
        for key, (jx, jy, _) in self.jacks.items():
            d = math.hypot(jx - x, jy - y)
            if d < bd:
                best, bd = key, d
        return best

    def _press(self, e):
        px, py = getattr(self, "plug", (-99, -99))
        if math.hypot(e.x - px, e.y - py) < 24:
            self.drag = {"moved": False}
            return
        for (x0, y0, x1, y1), fn in getattr(self, "buttons", []):
            if x0 <= e.x <= x1 and y0 <= e.y <= y1:
                self._act(fn)
                return
        key = self._jack_at(e.x, e.y, 26)
        if key:
            self._jack_menu(key, e)

    def _motion(self, e):
        if self.drag is not None:
            self.drag["moved"] = True
            self.drag["pos"] = (e.x, e.y)
            self._draw_cable((e.x, e.y))

    def _release(self, e):
        if self.drag is None:
            return
        moved = self.drag["moved"]
        self.drag = None
        key = self._jack_at(e.x, e.y, 40) if moved else None
        if key:
            name = self.jacks[key][2]["name"]
            row = self.jacks[key][2]
            if key == "home" and self._holder_key() == "home":
                pass  # already patched to the home program; nothing happens
            elif key != "home" and not row.get("queueable"):
                self.flash_msg(f"{name} doesn't use the GPU, so it can't take the cable")
            else:
                self._act(self.engine.give_gpu_to, name)
        self._draw_cable()

    def _jack_menu(self, key, e):
        row = self.jacks[key][2]
        name = row["name"]
        m = tk.Menu(self.win, tearoff=0, bg=T.WALNUT_DARK, fg=T.BRASS_LIGHT, activebackground=T.BRASS,
                    activeforeground=T.ENGRAVE, font=_font(T.MONO, 10))
        m.add_command(label=f"{name}: {row['status']}", state="disabled")
        m.add_separator()
        m.add_command(label="Start", command=lambda: self._act(self.engine.start, name))
        stop_label = "Stop (full stop: pause file first)" if key == "home" else "Stop"
        m.add_command(label=stop_label, command=lambda: self._confirm_stop(name, key))
        if row.get("queueable"):
            m.add_separator()
            m.add_command(label="Give it the GPU next", command=lambda: self._act(self.engine.give_gpu_to, name))
            m.add_command(label="Queue a GPU turn", command=lambda: self._act(self.engine.enqueue, name))
            waiting = [j for j in self.view["queue"].get("waiting", []) if j["key"] == key]
            if waiting:
                m.add_command(label="Take out of the queue",
                              command=lambda: self._act(self.engine.dequeue, str(waiting[0]["id"])))
        try:
            m.tk_popup(e.x_root, e.y_root)
        finally:
            m.grab_release()

    def _confirm_stop(self, name, key):
        from tkinter import messagebox
        if key == "home":
            ok = messagebox.askyesno(f"Stop {name}?", f"This writes {name}'s pause file (if one is set) so its "
                                     "watchdog stands down, then ends its processes.\n\n"
                                     f"Stop {name} now?", parent=self.win)
            if not ok:
                return
        self._act(self.engine.stop, name)

    def _act(self, fn, *args):
        self.flash_msg("working...", 30)

        def work():
            try:
                msg = fn(*args)
            except Exception as ex:
                msg = f"couldn't: {ex.args[0] if ex.args else ex}"
            self.win.after(0, lambda: self.flash_msg(str(msg)))
        threading.Thread(target=work, daemon=True).start()

    def _open_phone(self):
        webbrowser.open(f"http://127.0.0.1:{self.engine.cfg.server.port}/")
        return "opened the phone page in your browser"

    def show(self):
        self.win.deiconify()
        self.win.lift()
        self.win.focus_force()

    def close(self):
        self._closed = True
        self.win.destroy()
        if self.on_close:
            self.on_close()
