import ipaddress
import json
import urllib.request

from switchboard.server import client_ok, host_ok, serve

from .test_queue import make

NETS = [ipaddress.ip_network(n) for n in ("192.168.0.0/16", "100.64.0.0/10")]


def test_address_checks():
    assert client_ok("127.0.0.1", NETS, False)
    assert client_ok("192.168.1.20", NETS, True) and not client_ok("192.168.1.20", NETS, False)
    assert not client_ok("8.8.8.8", NETS, True)
    assert host_ok("127.0.0.1:8400", 8400, NETS) and host_ok("pc.tail1.ts.net:8400", 8400, NETS)
    assert not host_ok("evil.example:8400", 8400, NETS) and not host_ok("127.0.0.1:9999", 8400, NETS)


def test_api_end_to_end(tmp_path):
    eng, ops = make(tmp_path)
    eng.poll()
    httpd = serve(eng, host="127.0.0.1", port=0)
    port = httpd.server_address[1]
    try:
        base = f"http://127.0.0.1:{port}"
        v = json.loads(urllib.request.urlopen(base + "/api/status").read())
        assert v["holder"]["color"] == "green" and v["programs"][0]["name"] == "Renderer"
        assert b"Switchboard" in urllib.request.urlopen(base + "/").read()
        req = urllib.request.Request(base + "/api/queue", data=b'{"name": "upscaler"}', method="POST")
        try:
            urllib.request.urlopen(req)
            raise AssertionError("POST without the header must be refused")
        except urllib.error.HTTPError as e:
            assert e.code == 403
        req.add_header("X-Switchboard", "1")
        res = json.loads(urllib.request.urlopen(req).read())
        assert res["ok"] and "upscaler" in res["message"]
    finally:
        httpd.shutdown()


def test_icon_draws():
    from switchboard.icon import make_icon
    for c in ("green", "amber", "red", "grey"):
        assert make_icon(c).size == (64, 64)


def test_cli_help_and_check(tmp_path, capsys):
    from switchboard.cli import main
    assert main(["check", "--config", str(tmp_path / "missing.toml")]) == 1
