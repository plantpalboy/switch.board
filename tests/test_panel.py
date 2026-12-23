"""Opens the patch bay for real where a desktop exists (the Windows CI check); skipped elsewhere."""
import pytest

from .test_queue import make


def test_patch_bay_draws_and_cable_drag(tmp_path):
    tk = pytest.importorskip("tkinter")
    try:
        root = tk.Tk()
    except tk.TclError:
        pytest.skip("no desktop")
    root.withdraw()
    from switchboard.panel import PatchBay

    eng, ops = make(tmp_path)
    eng.enqueue("upscaler")
    eng.poll()
    pb = PatchBay(root, eng)
    root.update()
    assert "home" in pb.jacks and pb.c.find_withtag("cable")
    # drag the plug onto video-batch's jack: it goes to the front of the queue
    x, y, _ = pb.jacks["video-batch"]

    class E:
        pass
    for kind, (ex, ey) in (("_press", pb.plug), ("_motion", (x, y)), ("_release", (x, y))):
        e = E()
        e.x, e.y = ex, ey
        getattr(pb, kind)(e)
    for _ in range(20):
        root.update()
        if eng.queue.s.jobs and eng.queue.s.jobs[0].key == "video-batch":
            break
        root.after(50)
    assert eng.queue.s.jobs[0].key == "video-batch" or (eng.queue.s.current and eng.queue.s.current.key == "video-batch")
    pb.close()
    root.destroy()
