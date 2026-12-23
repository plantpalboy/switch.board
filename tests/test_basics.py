import pytest

from switchboard.config import ConfigError, from_dict
from switchboard.durations import format_secs, parse_run_for
from switchboard.joinfile import JoinFileError, discover, program_from_dict
from switchboard.ops import matches, parse_nvidia_smi, parse_schtasks_csv


def test_run_for():
    assert parse_run_for("30m") == 1800
    assert parse_run_for("1h30m") == 5400
    assert parse_run_for("45") == 2700
    assert parse_run_for("until-done") is None
    for bad in ("soon", "10x", "0m", "-5"):
        with pytest.raises(ValueError):
            parse_run_for(bad)
    assert format_secs(5400) == "1h30m" and format_secs(None) == "until done"


def test_join_file_defaults_and_errors():
    p = program_from_dict({"name": "a.b", "start": {"task": "AB"}, "gpu": "heavy", "run_for": "20m"})
    assert p.stop.task == "AB" and p.uses_gpu and p.run_for == 1200
    c = program_from_dict({"name": "c", "start": "python c.py", "process": "c.py"})
    assert c.start.command == "python c.py" and c.stop.kill
    for bad in ({"start": {"task": "x"}}, {"name": "home", "start": {"task": "x"}}, {"name": "x"},
                {"name": "x", "start": {"task": "x"}, "gpu": "lots"},
                {"name": "x", "start": {"task": "x"}, "status_url": "http://evil.example/"},
                {"name": "x", "start": {"task": "x"}, "run_for": "whenever"}):
        with pytest.raises(JoinFileError):
            program_from_dict(bad)


def test_discover_skips_broken_and_duplicates(tmp_path):
    for repo, text in (("one", 'name = "one"\nstart = { task = "One" }\n'), ("two", "name = \n"),
                       ("dup", 'name = "ONE"\nstart = { task = "Other" }\n')):
        (tmp_path / repo).mkdir()
        (tmp_path / repo / "switchboard.toml").write_text(text)
    progs, problems = discover([tmp_path])
    assert [p.name for p in progs] in (["one"], ["ONE"])
    assert len(problems) == 2


def test_examples_all_load():
    from pathlib import Path
    progs, problems = discover(files=sorted(Path(__file__).parent.parent.glob("examples/programs/*.toml")))
    assert not problems and len(progs) >= 3


def test_example_config_loads(tmp_path):
    import tomllib
    from pathlib import Path
    data = tomllib.loads((Path(__file__).parent.parent / "config.example.toml").read_text())
    cfg = from_dict(data, str(tmp_path / "config.toml"))
    assert cfg.home.break_limit_min == 60 and cfg.server.port == 8400
    with pytest.raises(ConfigError):
        from_dict({"home": {"break_limit_min": 5000}})
    with pytest.raises(ConfigError):
        from_dict({"nonsense": 1})


def test_parsers_and_matching():
    csv = '"\\Radio-Station","N/A","Running"\n"\\Renderer watchdog","12/18/2026 1:00:00 AM","Ready"\n'
    assert parse_schtasks_csv(csv) == {"radio-station": "Running", "renderer watchdog": "Ready"}
    assert parse_nvidia_smi("24576, 2048\n") == (24.0, 22.0)
    assert matches("renderer.py", "python.exe", r"python \\server\share\renderer.py")
    assert matches("ollama*.exe", "ollama app.exe", "")
    assert matches(r"C:\apps\render*monitor.py", "python.exe", r"python C:\apps\render\monitor.py")
    assert not matches(r"C:\apps\render*monitor.py", "python.exe", r"python C:\other\monitor.py")
