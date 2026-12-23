import sqlite3
from helpers import CRITERIA, make_sandbox, run, seed

# --- migration: build a DB with the OLD status CHECK and no sha columns, then open it ---
sb = make_sandbox()
(sb / "tix.db").unlink(missing_ok=True)
old = sqlite3.connect(sb / "tix.db")
old.executescript("""
CREATE TABLE tickets (
    id INTEGER PRIMARY KEY AUTOINCREMENT, ticket_key TEXT,
    type TEXT NOT NULL CHECK(type IN ('epic','story','task','bug','support')),
    title TEXT NOT NULL, description TEXT DEFAULT '',
    status TEXT NOT NULL DEFAULT 'todo' CHECK(status IN ('todo','in_progress','blocked','done')),
    priority TEXT NOT NULL DEFAULT 'med' CHECK(priority IN ('low','med','high','urgent')),
    parent_id INTEGER REFERENCES tickets(id), blocked_by INTEGER REFERENCES tickets(id),
    project TEXT DEFAULT '', team TEXT DEFAULT '', assignee TEXT DEFAULT '', model TEXT DEFAULT '',
    tags TEXT DEFAULT '', created_at TEXT NOT NULL, updated_at TEXT NOT NULL);
CREATE INDEX idx_tickets_status ON tickets(status);
CREATE TABLE notes (id INTEGER PRIMARY KEY AUTOINCREMENT,
    ticket_id INTEGER NOT NULL REFERENCES tickets(id) ON DELETE CASCADE,
    author TEXT DEFAULT '', text TEXT NOT NULL, created_at TEXT NOT NULL);
INSERT INTO tickets (ticket_key,type,title,status,project,model,created_at,updated_at)
  VALUES ('TT-1','task','old one','in_progress','Test Proj','haiku','2026-01-01','2026-01-01'),
         ('TT-2','task','old two','done','Test Proj','haiku','2026-01-01','2026-01-01');
INSERT INTO notes (ticket_id,text,created_at) VALUES (1,'keep me','2026-01-01');
""")
old.commit(); old.close()

rc, out, err = run(sb, "list")
assert rc == 0 and "old one" in out and "old two" in out, (out, err)
for _ in range(2):  # second open proves the migration is idempotent
    run(sb, "list")
db = sqlite3.connect(sb / "tix.db")
cols = {r[1] for r in db.execute("pragma table_info(tickets)")}
assert {"staging_sha", "prod_sha"} <= cols
assert "on_staging" in db.execute("select sql from sqlite_master where name='tickets'").fetchone()[0]
assert db.execute("select count(*) from tickets").fetchone()[0] == 2
assert db.execute("select text from notes where ticket_id=1").fetchone()[0] == "keep me"
assert db.execute("select count(*) from sqlite_master where name='idx_tickets_status'").fetchone()[0] == 1
assert db.execute("pragma integrity_check").fetchone()[0] == "ok"
db.close()

# --- behaviour ---
sb = make_sandbox()
k = seed(sb)
rc, out, err = run(sb, "update", k, "--status", "on_staging", "--staging-sha", "ABCDEF1234")
assert rc == 0, err
assert k in run(sb, "list", "--status", "on_staging")[1]          # "what's ready for prod?"
row = run(sb, "list", "--status", "on_staging")[1]
assert "stg:abcdef1" in row, row                                   # sha stored lowercase, shown short
assert "staging_sha: abcdef1234" in run(sb, "show", k)[1]
assert k in run(sb, "list", "--open")[1]                          # on_staging is still open

rc, out, err = run(sb, "update", k, "--status", "in_prod", "--no-note-reason", "test", "--prod-sha", "abcdef1234567890abcdef1234567890abcdef12")
assert rc == 0, err
assert k in run(sb, "list", "--status", "in_prod")[1]
assert k not in run(sb, "list", "--open")[1]                      # shipped = no longer open work
assert "prod_sha: abcdef1234567890abcdef1234567890abcdef12" in run(sb, "show", k)[1]

# bad sha is rejected and writes nothing; "" clears
rc, out, err = run(sb, "update", k, "--prod-sha", "not-a-sha")
assert rc != 0 and "hex" in (out + err)
assert "prod_sha: abcdef12" in run(sb, "show", k)[1]
assert run(sb, "update", k, "--staging-sha", "")[0] == 0
assert "staging_sha: \n" in run(sb, "show", k)[1]

# changes are recorded as events, and add accepts the new statuses
db = sqlite3.connect(sb / "tix.db")
fields = {r[0] for r in db.execute("select field from ticket_events")}
assert {"status", "prod_sha"} <= fields, fields
rc, out, err = run(sb, "add", "direct", "--project", "TT", "--model", "haiku", "--desc", CRITERIA, "--status", "on_staging")
assert rc == 0, err
print("ti98 ok")
