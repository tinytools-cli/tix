import sqlite3
from helpers import CRITERIA, make_sandbox, run, seed

sb = make_sandbox()
k = seed(sb)

def add(title, *extra):
    rc, out, err = run(sb, "add", title, "--project", "TT", "--model", "haiku", "--desc", CRITERIA, *extra)
    assert rc == 0, err
    return out.split()[1]

# update: person stored lowercase, status+blocked-on in one call
rc, out, err = run(sb, "update", k, "--status", "blocked", "--blocked-on", "Carol")
assert rc == 0, err
rc, out, err = run(sb, "show", k)
assert "blocked_on: carol" in out and "status: blocked" in out, out
assert "blocked_by: None" in out

# add with --blocked-on; ticket key stored uppercase
k2 = add("waits on person", "--blocked-on", "DAN", "--status", "blocked")
k3 = add("waits on ticket", "--blocked-on", "tt-1")
assert "blocked_on: dan" in run(sb, "show", k2)[1]
assert "blocked_on: TT-1" in run(sb, "show", k3)[1]
k4 = add("not blocked")

# list filter, case-insensitive
out = run(sb, "list", "--blocked-on", "CAROL")[1]
assert k in out and k2 not in out and k3 not in out and k4 not in out, out
assert "⏳carol" in out
assert k3 in run(sb, "list", "--blocked-on", "tt-1")[1]
assert "no tickets" in run(sb, "list", "--blocked-on", "nobody")[1]
# unfiltered list marks it only where set
full = run(sb, "list")[1]
assert [l for l in full.splitlines() if k4 in l and "⏳" not in l]

# coexists with blocked_by
rc, out, err = run(sb, "update", k4, "--blocked-by", k, "--blocked-on", "jack")
assert rc == 0, err
out = run(sb, "show", k4)[1]
assert "blocked_on: jack" in out and "blocked_by:" in out and "blocked_by: None" not in out, out

# clear (TI-128: only together with leaving `blocked`)
assert run(sb, "update", k, "--blocked-on", "")[0] != 0
assert run(sb, "update", k, "--blocked-on", "", "--status", "todo")[0] == 0
assert "blocked_on: carol" not in run(sb, "show", k)[1]
assert k not in run(sb, "list", "--blocked-on", "carol")[1]

# migration: DB without the column (drop it via rebuild), rows survive, idempotent
db = sb / "tix.db"
c = sqlite3.connect(db)
c.execute("DROP INDEX IF EXISTS idx_tickets_blocked_on")
c.execute("ALTER TABLE tickets DROP COLUMN blocked_on")
c.commit(); c.close()
rc, out, err = run(sb, "list")
assert rc == 0 and k2 in out, err
assert run(sb, "update", k2, "--blocked-on", "Jack")[0] == 0
assert run(sb, "list")[0] == 0
assert "blocked_on: jack" in run(sb, "show", k2)[1]

# migration from pre-TI-98 status CHECK (rebuild path) keeps working
c = sqlite3.connect(db)
c.execute("PRAGMA foreign_keys=OFF"); c.execute("PRAGMA legacy_alter_table=ON")
# the old CHECK rejects the newer statuses
c.execute("UPDATE tickets SET status='done' WHERE status IN ('on_staging','in_prod')")
c.execute("ALTER TABLE tickets RENAME TO tickets_x")
c.execute("""CREATE TABLE tickets (id INTEGER PRIMARY KEY AUTOINCREMENT, ticket_key TEXT,
 type TEXT NOT NULL CHECK(type IN ('epic','story','task','bug','support')), title TEXT NOT NULL,
 description TEXT DEFAULT '', status TEXT NOT NULL DEFAULT 'todo' CHECK(status IN ('todo','in_progress','blocked','done')),
 priority TEXT NOT NULL DEFAULT 'med', parent_id INTEGER, blocked_by INTEGER, project TEXT DEFAULT '',
 team TEXT DEFAULT '', assignee TEXT DEFAULT '', model TEXT DEFAULT '', tags TEXT DEFAULT '',
 created_at TEXT NOT NULL, updated_at TEXT NOT NULL)""")
c.execute("INSERT INTO tickets (id,ticket_key,type,title,description,status,priority,parent_id,blocked_by,project,team,assignee,model,tags,created_at,updated_at) "
          "SELECT id,ticket_key,type,title,description,status,priority,parent_id,blocked_by,project,team,assignee,model,tags,created_at,updated_at FROM tickets_x")
c.execute("DROP TABLE tickets_x"); c.commit(); c.close()
rc, out, err = run(sb, "list")
assert rc == 0 and k2 in out, err
r = run(sb, "update", k2, "--status", "on_staging", "--blocked-on", "dan"); assert r[0] == 0, r
assert "blocked_on: dan" in run(sb, "show", k2)[1]
print("ti101 ok")
