"""TI-127: a refused web write must answer 4xx with a reason and must not keep the write lock.
Runs the real server on a spare port; every write check comes from a separate process."""
import subprocess
import time
from helpers import CRITERIA, PY, Server, make_sandbox, run, seed

sb = make_sandbox()
epic = seed(sb)
rc, out, err = run(sb, "add", "child", "--project", "TT", "--model", "haiku", "--desc", CRITERIA, "--parent", epic, "--type", "support")
assert rc == 0, err
child = out.split()[1]
rc, out, err = run(sb, "add", "waits", "--project", "TT", "--model", "haiku", "--desc", CRITERIA, "--blocked-by", child, "--type", "support")
assert rc == 0, err
waits = out.split()[1]

PROBE = ("import sqlite3,sys; c=sqlite3.connect(sys.argv[1], timeout=1, isolation_level=None); "
         "c.execute('BEGIN IMMEDIATE'); c.execute('ROLLBACK')")
NEW = {"title": "x", "project": "TT", "model": "haiku", "description": CRITERIA}
# (method, path, body, expected status, text the reason must contain)
CASES = [
    ("DELETE", f"/api/tickets/{epic}", None, 409, child),
    ("DELETE", f"/api/tickets/{child}", None, 409, waits),
    ("PATCH", f"/api/tickets/{epic}", {"status": "bogus"}, 400, "in_progress"),
    ("PATCH", f"/api/tickets/{epic}", {"type": "bogus"}, 400, "epic"),
    ("PATCH", f"/api/tickets/{epic}", {"priority": "bogus"}, 400, "urgent"),
    ("PATCH", f"/api/tickets/{epic}", {"parent_id": "99999"}, 404, "no such ticket"),
    ("POST", "/api/tickets", {**NEW, "status": "bogus"}, 400, "in_progress"),
    ("POST", "/api/tickets", {**NEW, "type": "bogus"}, 400, "epic"),
    ("POST", "/api/tickets", {**NEW, "parent_id": "99999"}, 404, "no such ticket"),
]


failures = []
for method, path, body, want, reason in CASES:
    with Server(sb) as web:  # a new server each time, so one leaked lock can't hide another
        code, answer = web.request(method, path, body)
        name = f"{method} {path} {body or ''}"
        if code != want or reason not in str(answer):
            failures.append(f"{name}: expected {want} mentioning {reason!r}, got {code} {answer}")
        if subprocess.run([PY, "-c", PROBE, str(sb / "tix.db")], capture_output=True).returncode:
            failures.append(f"{name}: write lock still held afterwards")
assert not failures, "\n  " + "\n  ".join(failures)

# End to end: after the refusals, on ONE live server, the CLI writes at once and nothing was lost.
with Server(sb) as web:
    for method, path, body, *_ in CASES:
        web.request(method, path, body)
    t0 = time.time()
    rc, out, err = run(sb, "note", "add", epic, "still writable")
    assert rc == 0 and time.time() - t0 < 10, (rc, time.time() - t0, err)
    assert web.request("GET", f"/api/tickets/{epic}")[0] == 200
    code, found = web.request("GET", "/api/tickets?q=ticket+SEED")  # web search = CLI search
    assert [t["ticket_key"] for t in found] == [epic], found
    # refused POSTs must not have burned ticket numbers
    code, new = web.request("POST", "/api/tickets", NEW)
    assert code == 200 and new["ticket_key"] == "TT-4", (code, new)
    for key in (waits, child, epic):  # once nothing points at them, deletes work
        assert web.request("DELETE", f"/api/tickets/{key}")[0] == 200, key
print(f"ok: {len(CASES)} refused web writes answer 4xx and leave the database writable")
