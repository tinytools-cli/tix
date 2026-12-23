"""Shared test plumbing. Every test runs a throwaway COPY of the code against a NEW, empty database
in its own temp dir, with HOME pointed there too. Nothing here ever reads an existing database.
The temp dirs are deleted when the test process ends, pass or fail.

Works for both layouts: cli.py/db.py/web.py side by side, or a `tix/` package."""
import atexit
import http.client
import importlib
import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PY = sys.executable
PACKAGE = (ROOT / "tix" / "cli.py").exists()
CODE = ROOT / "tix" if PACKAGE else ROOT
CLI = [PY, "-m", "tix.cli" if PACKAGE else "cli"]
CRITERIA = "## Acceptance Criteria\n- it works"  # a new ticket is refused without it


def make_sandbox():
    d = Path(tempfile.mkdtemp(prefix="tixtest-"))
    atexit.register(shutil.rmtree, d, ignore_errors=True)
    code = code_dir(d)
    code.mkdir(exist_ok=True)
    for f in ("cli.py", "db.py", "web.py") + (("__init__.py",) if PACKAGE else ()):
        shutil.copy(CODE / f, code / f)
    shutil.copytree(CODE / "static", code / "static")
    (d / "home").mkdir()
    return d


def code_dir(sandbox):
    return sandbox / "tix" if PACKAGE else sandbox


def environ(sandbox, env=None):
    drop = ("TZ", "CLAUDECODE")  # both change what the CLI prints
    e = {k: v for k, v in os.environ.items() if not k.startswith("TIX_") and k not in drop}
    e.update(HOME=str(sandbox / "home"), PYTHONPATH=str(sandbox), TIX_DB_PATH=str(sandbox / "tix.db"),
             TIX_AGENT="tester", TIX_NO_UPDATE_CHECK="1")
    e.update(env or {})
    return e


def run(sandbox, *args, stdin=None, env=None):
    p = subprocess.run([*CLI, *args], input=stdin, env=environ(sandbox, env), cwd=sandbox,
                       capture_output=True, text=True)
    return p.returncode, p.stdout, p.stderr


def ok(sandbox, *args, **kw):
    """run(), but it must succeed; returns stdout."""
    rc, out, err = run(sandbox, *args, **kw)
    assert rc == 0, (args, rc, out, err)
    return out


def seed(sandbox):
    """Register project 'TT' and add one ticket, assigned to Alice; returns the ticket key."""
    ok(sandbox, "project", "add", "Test Proj", "--key", "TT", "--folder", str(sandbox / "proj"))
    return ok(sandbox, "add", "seed ticket", "--project", "TT", "--model", "haiku", "--assignee", "Alice",
              "--desc", CRITERIA).split()[1]


def add(sandbox, title, *extra):
    """Add a ticket to TT; returns its key."""
    return ok(sandbox, "add", title, "--project", "TT", "--model", "haiku", "--type", "support", "--desc", CRITERIA, *extra).split()[1]


def field(sandbox, key, name):
    """One field of `tix show`, as printed."""
    for line in ok(sandbox, "show", key).splitlines():
        if line.startswith(f"{name}: "):
            return line[len(name) + 2:]
    raise AssertionError(f"no field {name}")


def load(sandbox, module):
    """Import the sandbox's own copy of 'db' or 'cli' into this process."""
    os.environ.update(HOME=str(sandbox / "home"), TIX_DB_PATH=str(sandbox / "tix.db"))
    sys.path.insert(0, str(sandbox))
    m = importlib.import_module(f"tix.{module}" if PACKAGE else module)
    assert Path(m.__file__).is_relative_to(sandbox), m.__file__
    return m


class Server:
    """The real web app on a spare port: `with Server(sandbox) as web: web.request("GET", "/api/meta")`."""

    def __init__(self, sandbox, env=None):
        self.sandbox, self.env = sandbox, env

    def __enter__(self):
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            self.port = s.getsockname()[1]
        app = "tix.web:app" if PACKAGE else "web:app"
        self.proc = subprocess.Popen(
            [PY, "-m", "uvicorn", app, "--host", "127.0.0.1", "--port", str(self.port), "--log-level", "critical"],
            cwd=self.sandbox, env=environ(self.sandbox, self.env), stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        for _ in range(100):
            try:
                self.request("GET", "/api/meta")
                return self
            except OSError:
                time.sleep(0.1)
        self.__exit__()
        raise AssertionError("the test web server did not start")

    def __exit__(self, *exc):
        self.proc.kill()
        self.proc.wait()

    def request(self, method, path, body=None, headers=None):
        """(status code, parsed JSON). headers replace the usual ones; a None value leaves that one out."""
        headers = {"Content-Type": "application/json", **(headers or {})}
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=60)
        try:
            conn.request(method, path, body=json.dumps(body) if body is not None else None,
                         headers={k: v for k, v in headers.items() if v is not None})
            r = conn.getresponse()
            return r.status, json.loads(r.read())
        finally:
            conn.close()
