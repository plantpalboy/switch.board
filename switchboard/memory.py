"""The RAM and GPU memory check done before any job starts.

Many GPU apps keep their models in system RAM even after they free GPU memory, so emptying the card is not enough:
a borrower that spills onto the CPU can still run the PC out of RAM. Both are checked, every time.
"""
from __future__ import annotations

from dataclasses import dataclass


@dataclass
class Reading:
    ram_total: float | None = None
    ram_free: float | None = None
    vram_total: float | None = None
    vram_free: float | None = None

    def as_dict(self):
        return {"ram_total_gb": self.ram_total, "ram_free_gb": self.ram_free,
                "vram_total_gb": self.vram_total, "vram_free_gb": self.vram_free}


def read(ops) -> Reading:
    r = Reading()
    try:
        r.ram_total, r.ram_free = ops.ram()
    except Exception:
        pass
    try:
        v = ops.vram()
        if v:
            r.vram_total, r.vram_free = v
    except Exception:
        pass
    return r


def check_fit(reading: Reading, prog, mem_cfg):
    """Returns (ok, message). The message says what's short, in plain words, so a held job explains itself."""
    need_ram = prog.needs_ram_gb + mem_cfg.min_free_ram_gb
    short = []
    if reading.ram_free is None:
        short.append("couldn't read free RAM")
    elif reading.ram_free < need_ram:
        short.append(f"needs {need_ram:g} GB of free RAM, {reading.ram_free:.1f} GB free")
    if prog.uses_gpu:
        need_vram = prog.needs_vram_gb + (mem_cfg.min_free_vram_gb if prog.gpu == "heavy" else 0)
        if reading.vram_free is None:
            if prog.needs_vram_gb:
                short.append("couldn't read GPU memory (is nvidia-smi on the PATH?)")
        elif reading.vram_free < need_vram:
            short.append(f"needs {need_vram:g} GB of free GPU memory, {reading.vram_free:.1f} GB free")
    if short:
        return False, f"{prog.name} " + "; ".join(short)
    return True, ""
