"""TI-131: the web server refuses host names it doesn't know (DNS rebinding) and writes sent by other
sites' pages, needs a JSON content type, and never creates folders."""
from helpers import CODE, Server, field, load, make_sandbox, ok, run, seed

sb = make_sandbox()
key = seed(sb)
ticket = f"/api/tickets/{key}"

with Server(sb) as web:
    here = f"127.0.0.1:{web.port}"

    # Host: reads and writes alike
    for bad in ("evil.example", f"evil.example:{web.port}", "localhost.evil.example", "127.0.0.1.evil.example",
                "evil@localhost", "", "a b", "[::1", "tix.example.com"):
        for method, body in (("GET", None), ("PATCH", {"title": "hacked"}), ("DELETE", None)):
            code, answer = web.request(method, ticket, body, {"Host": bad})
            assert code in (400, 403), (method, bad, code, answer)
    assert "TIX_WEB_HOSTS" in web.request("GET", ticket, headers={"Host": "evil.example"})[1]["detail"]
    for good in (here, "localhost", f"LOCALHOST:{web.port}", "localhost:9000", "[::1]:8791", "127.0.0.1"):
        assert web.request("GET", ticket, headers={"Host": good})[0] == 200, good

    # Origin: writes only
    for bad in ("https://evil.example", "null", f"http://127.0.0.1:{web.port + 1}", "http://localhost",
                f"http://localhost:{web.port}", "", "http://"):
        for method, path, body in (("PATCH", ticket, {"title": "hacked"}), ("DELETE", ticket, None),
                                   ("POST", "/api/teams", {"name": "hacked"})):
            code, answer = web.request(method, path, body, {"Origin": bad})
            assert code == 403, (method, bad, code, answer)
        assert web.request("GET", ticket, headers={"Origin": bad})[0] == 200
    assert web.request("PATCH", ticket, {"title": "same origin"}, {"Origin": f"http://{here}"})[0] == 200
    assert web.request("PATCH", ticket, {"title": "tunnel"}, {"Host": "localhost:9000", "Origin": "http://localhost:9000"})[0] == 200
    assert web.request("PATCH", ticket, {"title": "script"})[0] == 200  # no Origin: not a browser
    assert field(sb, key, "title") == "script"
    assert "hacked" not in ok(sb, "team", "list")

    # A page may send a write without a content type and without a preflight request
    assert web.request("POST", "/api/teams", {"name": "typeless"}, {"Content-Type": None})[0] == 422
    assert "typeless" not in ok(sb, "team", "list")

    # Projects: the path is recorded, the folder is not made
    folder = sb / "from" / "web"
    code, p = web.request("POST", "/api/projects", {"name": "Web made", "folder": str(folder), "key": "WM"})
    assert code == 200 and p["folder"] == str(folder), p
    assert web.request("POST", "/api/projects", {"name": "Web made", "folder": f"{folder}2"})[1]["_state"] == "updated"
    assert not (sb / "from").exists()
    assert "MISSING" in ok(sb, "project", "list")
ok(sb, "project", "add", "Cli made", "--key", "CM", "--folder", str(sb / "from" / "cli"))
assert (sb / "from" / "cli").is_dir()

# Extra names. The proxy may keep the Host it was asked for, or replace it with ours.
env = {"TIX_WEB_HOSTS": "tix.example.com, https://box.example.net:8791/ other.example"}
with Server(sb, env) as web:
    for host in ("tix.example.com", "box.example.net:8791", "box.example.net", "other.example"):
        assert web.request("GET", ticket, headers={"Host": host})[0] == 200, host
    assert web.request("GET", ticket, headers={"Host": "evil.example"})[0] == 403
    for host in ("box.example.net:8791", f"127.0.0.1:{web.port}"):
        def write(origin):
            return web.request("PATCH", ticket, {"title": "t"}, {"Host": host, "Origin": origin})[0]
        assert write("https://box.example.net:8791") == 200
        assert write("https://box.example.net:8793") == 403  # another service on the same machine
        assert write("https://evil.example") == 403
        assert write("https://tix.example.com") == 200

# init and doctor say how to add a name
for cmd in ("init", "doctor"):
    out = run(sb, cmd, env=env)[1]
    assert "TIX_WEB_HOSTS" in out and "tix.example.com" in out and "localhost" in out, out

# This installation's own address, if the code has one, works without any setting
own = load(sb, "db").EXTRA_HOSTS
with Server(sb) as web:
    for host in own:
        for sent in (host, f"127.0.0.1:{web.port}"):
            assert web.request("PATCH", ticket, {"title": "own"}, {"Host": sent, "Origin": f"https://{host}"})[0] == 200
print("ok: foreign hosts, foreign origins, content type, no folders from the web")
