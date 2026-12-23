"""TI-124: `tix init` (idempotent first-run setup), `tix doctor` (read-only health check), `tix --version`."""
import sqlite3
from helpers import make_sandbox, run

sb = make_sandbox()
db = sb / "tix.db"
assert not db.exists()

# doctor on a missing DB: FAIL, exit 1, and it must NOT create the DB
rc, out, err = run(sb, "doctor")
assert rc == 1, (rc, out, err)
assert "FAIL database" in out and "tix init" in out, out
assert not db.exists(), "doctor created the database"

# first init: creates DB, registers General/GEN, points at the setup doc
rc, out, err = run(sb, "init")
assert rc == 0, (out, err)
assert db.exists()
assert "created" in out and "GEN" in out and "AGENT_SETUP.md" in out and "tix version" in out, out
assert "already initialised" not in out, out

def projects():
    c = sqlite3.connect(db); r = c.execute("select key, name from projects order by key").fetchall(); c.close(); return r
assert projects() == [("GEN", "General")], projects()

# second init: changes nothing, says so, exit 0
before = db.read_bytes()
rc, out, err = run(sb, "init")
assert rc == 0, (out, err)
assert "already initialised -- nothing changed" in out, out
assert projects() == [("GEN", "General")]
assert db.read_bytes() == before, "second init modified the DB"

# init --project registers a named project; repeating it is a no-op
rc, out, err = run(sb, "init", "--project", "Widgets", "--key", "WDG")
assert rc == 0 and "WDG" in out, (out, err)
assert ("WDG", "Widgets") in projects()
rc, out, err = run(sb, "init", "--project", "Widgets", "--key", "WDG")
assert rc == 0 and "already initialised" in out, out
assert len(projects()) == 2
# --key without --project is a usage error
assert run(sb, "init", "--key", "ZZ")[0] != 0

# doctor on a healthy DB: all OK except possibly PATH (test sandbox is not installed), never writes
before = db.read_bytes()
rc, out, err = run(sb, "doctor")
lines = out.strip().splitlines()
assert len(lines) == 5, out
assert lines[0].startswith("OK   database") and lines[1].startswith("OK   schema"), out
assert lines[2].startswith("OK   version") and lines[3].startswith("OK   web hosts") and lines[4].split(":")[0] in ("OK   PATH", "FAIL PATH"), out
assert rc == (1 if lines[4].startswith("FAIL") else 0), (rc, out)
assert db.read_bytes() == before, "doctor modified the DB"

# --version
rc, out, err = run(sb, "--version")
assert rc == 0 and out.startswith("tix, version "), (out, err)
print("ok test_ti124_init_doctor")
