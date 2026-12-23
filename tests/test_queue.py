"""The GPU turn order, with and without a home program, against a pretend PC."""
import pytest

from switchboard.config import from_dict
from switchboard.engine import Engine
from switchboard.ops import Proc

from .fakes import FakeOps


def make(tmp_path, programs=None, **home):
    ops = FakeOps()
    ops.ports |= {8421}
    progs = programs or [
        {"name": "upscaler", "start": {"command": "python upscale.py"}, "process": "upscale.py", "gpu": "heavy",
         "run_for": "20m", "needs_ram_gb": 6},
        {"name": "video-batch", "start": {"task": "VideoBatch"}, "gpu": "heavy", "run_for": "until-done"},
        {"name": "dashboard", "start": {"task": "Dashboard"}, "port": 8450, "gpu": "none"},
    ]
    cfg = from_dict({"state_file": str(tmp_path / "state.json"), "program": progs,
                     "home": {"enabled": True, "name": "Renderer", "headers": {"X-Requested-By": "switchboard"},
                              "pause_file": str(tmp_path / "home" / "PAUSE"),
                              "processes": ["renderer.py", "renderer-worker*"], "start_task": "Renderer watchdog",
                              **home},
                     "ollama": {"enabled": True}},
                    str(tmp_path / "config.toml"))
    return Engine(cfg, ops, clock=ops.clock), ops


def run(eng, ops, secs, step=5):
    for _ in range(int(secs / step)):
        ops.clock.advance(step)
        eng.poll()


def test_home_holds_gpu_by_default(tmp_path):
    eng, ops = make(tmp_path)
    eng.poll()
    assert eng.holder()["color"] == "green"
    assert ops.home.calls == []


def test_timed_job_borrows_and_gives_back(tmp_path):
    eng, ops = make(tmp_path)
    ops.home.ready_after = 60
    ops.ollama_models = ["qwen3.8:27b"]
    eng.enqueue("upscaler")
    eng.poll()
    assert ops.home.calls[0]["on"] and ops.home.calls[0]["who"] == "Switchboard: upscaler"
    assert eng.queue.s.phase == "asking" and not any(c[0] == "launch" for c in ops.log)
    run(eng, ops, 70)                                   # the home program says ready
    assert eng.queue.s.phase == "running"
    assert ops.ollama_models == []                      # Ollama emptied before the job loaded
    assert eng.holder()["color"] == "amber"
    run(eng, ops, 20 * 60)                              # renewed along the way, then time up
    assert sum(1 for c in ops.home.calls if c.get("on")) >= 3
    assert ("kill", [5001]) in ops.log
    assert ops.home.calls[-1] == {"on": False}
    assert eng.queue.s.phase == "idle" and eng.holder()["color"] == "green"


def test_until_done_job_ends_when_its_task_ends(tmp_path):
    eng, ops = make(tmp_path)
    eng.enqueue("video-batch")
    run(eng, ops, 10)
    assert ops.tasks["videobatch"] == "Running"
    run(eng, ops, 60)
    assert eng.queue.s.phase == "running"
    ops.tasks["videobatch"] = "Ready"
    run(eng, ops, 10)
    assert eng.queue.s.history[0].reason == "finished"
    assert ops.home.calls[-1] == {"on": False}


def test_break_limit_stops_a_long_job(tmp_path):
    eng, ops = make(tmp_path, break_limit_min=30)
    eng.enqueue("video-batch")
    run(eng, ops, 31 * 60)
    assert "break limit" in eng.queue.s.history[0].reason
    assert ("end_task", "VideoBatch") in ops.log


def test_waits_while_someone_else_borrows(tmp_path):
    eng, ops = make(tmp_path)
    ops.home.post({"on": True, "who": "nightly-job", "minutes": 10})
    eng.enqueue("upscaler")
    run(eng, ops, 30)
    assert "nightly-job" in eng.queue.s.message and eng.queue.s.phase == "idle"
    ops.home.post({"on": False})
    run(eng, ops, 10)
    assert eng.queue.s.phase in ("asking", "running")


def test_rest_between_breaks_and_next_job(tmp_path):
    eng, ops = make(tmp_path)
    eng.enqueue("video-batch")
    eng.enqueue("upscaler")
    run(eng, ops, 60)
    ops.tasks["videobatch"] = "Ready"
    run(eng, ops, 10)
    # upscaler (20m) fits in what's left of the hour, so it runs in the same break
    assert eng.queue.s.current and eng.queue.s.current.name == "upscaler"


def test_ram_short_holds_job_without_bothering_home(tmp_path):
    eng, ops = make(tmp_path)
    ops.ram_free = 8.0                                   # needs 6 + 4 kept free
    eng.enqueue("upscaler")
    run(eng, ops, 10)
    assert ops.home.calls == []
    assert "RAM" in eng.queue.s.message


def test_gpu_memory_short_after_lend_gives_back(tmp_path):
    progs = [{"name": "big", "start": {"command": "python big.py"}, "gpu": "heavy", "run_for": "10m",
              "needs_vram_gb": 23}]
    eng, ops = make(tmp_path, programs=progs)
    eng.enqueue("big")
    run(eng, ops, 10)
    assert not any(c[0] == "launch" for c in ops.log)
    assert ops.home.calls[-1] == {"on": False}
    assert "GPU memory" in eng.queue.s.message


def test_give_back_stops_job_and_pauses(tmp_path):
    eng, ops = make(tmp_path)
    eng.enqueue("upscaler")
    run(eng, ops, 10)
    assert eng.queue.s.phase == "running"
    eng.give_back()
    assert ops.home.calls[-1] == {"on": False} and eng.queue.s.paused
    assert eng.holder()["color"] == "green"


def test_cable_to_non_gpu_program_is_refused(tmp_path):
    eng, ops = make(tmp_path)
    with pytest.raises(ValueError):
        eng.give_gpu_to("dashboard")


def test_home_full_stop_writes_pause_before_ending_processes(tmp_path):
    eng, ops = make(tmp_path)
    pause = tmp_path / "home" / "PAUSE"
    ops.procs = [Proc(10, "python.exe", r"python C:\apps\renderer.py"), Proc(11, "renderer-worker.exe", ""),
                 Proc(12, "python.exe", r"python C:\other\something.py")]
    eng.stop("home")
    assert pause.read_text().startswith("Switchboard")
    assert ("kill", [10, 11]) in ops.log                # never the unrelated process
    eng.start("home")
    assert not pause.exists() and ("run_task", "Renderer watchdog") in ops.log


def test_start_home_refuses_someone_elses_pause(tmp_path):
    eng, ops = make(tmp_path)
    f = tmp_path / "home" / "PAUSE"
    f.parent.mkdir(parents=True)
    f.write_text("an import is running")
    with pytest.raises(RuntimeError):
        eng.start("home")
    eng.start("home", force=True)
    assert not f.exists()


def test_unexpected_stop_turns_red(tmp_path):
    eng, ops = make(tmp_path)
    ops.ports.add(8450)
    eng.poll()
    ops.ports.discard(8450)
    eng.poll()
    assert eng.holder()["color"] == "red"
    eng.ack()
    assert eng.holder()["color"] == "green"
    ops.ports.add(8450)
    eng.poll()
    eng.stop("dashboard")                              # stopped on purpose: no red
    ops.ports.discard(8450)
    eng.poll()
    assert eng.holder()["color"] == "green"


def test_queue_survives_restart(tmp_path):
    eng, ops = make(tmp_path)
    ops.ports.discard(8421)                             # home program down: queue waits
    eng.enqueue("upscaler")
    eng.poll()
    eng2, _ = make(tmp_path)
    assert [j.name for j in eng2.queue.s.jobs] == ["upscaler"]


def make_plain(tmp_path, **extra):
    """No home program: the GPU is simply free and jobs take turns."""
    ops = FakeOps()
    progs = [{"name": "upscaler", "start": {"command": "python upscale.py"}, "process": "upscale.py", "gpu": "heavy",
              "run_for": "20m"},
             {"name": "nightly", "start": {"task": "Nightly"}, "gpu": "heavy"}]
    cfg = from_dict({"state_file": str(tmp_path / "state.json"), "program": progs, "ollama": {"enabled": False},
                     **extra}, str(tmp_path / "config.toml"))
    return Engine(cfg, ops, clock=ops.clock), ops


def test_without_home_jobs_run_straight_away(tmp_path):
    eng, ops = make_plain(tmp_path)
    eng.poll()
    assert eng.holder()["text"] == "GPU free"
    eng.enqueue("upscaler")
    run(eng, ops, 10)
    assert eng.queue.s.phase == "running" and ("launch", "python upscale.py") in ops.log
    assert not any(c[1].endswith("/api/gpu-lend") for c in ops.log if len(c) > 1 and isinstance(c[1], str))


def test_lock_while_running_holds_the_queue(tmp_path):
    eng, ops = make_plain(tmp_path, lock_while_running=["nightly"])
    ops.tasks["nightly"] = "Running"
    eng.poll()
    with pytest.raises(ValueError):
        eng.enqueue("upscaler")
    ops.tasks["nightly"] = "Ready"
    eng.poll()
    assert "queued" in eng.enqueue("upscaler")


def test_home_answers_to_its_name(tmp_path):
    eng, ops = make(tmp_path)
    eng.stop("Renderer")
    assert (tmp_path / "home" / "PAUSE").exists()
    eng.start("renderer")
    assert not (tmp_path / "home" / "PAUSE").exists()
