"""The drop-in lend API example behaves the way Switchboard expects."""
import importlib.util
from pathlib import Path

from .fakes import Clock

spec = importlib.util.spec_from_file_location(
    "gpu_lend", Path(__file__).parent.parent / "examples" / "lend_api" / "gpu_lend.py")
gpu_lend = importlib.util.module_from_spec(spec)
spec.loader.exec_module(gpu_lend)


def test_lend_cycle():
    clock = Clock()
    freed, reloaded = [], []
    lend = gpu_lend.GpuLend(free_gpu=lambda: freed.append(1), reload_gpu=lambda: reloaded.append(1), clock=clock)
    assert lend.view()["lent"] is False
    status, v = lend.handle({"on": True, "who": "Switchboard: job", "minutes": 10})
    assert status == 200 and v["lent"] and not v["ready"]
    lend.make_ready()
    assert lend.view()["ready"] and freed == [1]
    clock.advance(11 * 60)                              # not renewed: runs out by itself
    assert not lend.is_lent()
    status, v = lend.handle({"on": True, "who": "Switchboard: job", "minutes": 10})
    assert status == 409                                # cooldown
    clock.advance(10 * 60)
    assert lend.handle({"on": True, "who": "x", "minutes": 999})[1]["until"] == clock() + 60 * 60
    assert lend.handle({"on": False})[1]["lent"] is False


def test_bad_bodies():
    lend = gpu_lend.GpuLend()
    assert lend.handle([])[0] == 400
    assert lend.handle({"on": True, "minutes": "soon"})[0] == 400
