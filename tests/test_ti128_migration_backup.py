"""TI-128: a database that needs an upgrade is copied first; one that doesn't is not; a failing
upgrade makes one copy, not one per command; no copy possible = no upgrade."""
import os
import sqlite3
import stat
import subprocess
from helpers import CRITERIA, PACKAGE, PY, environ, make_sandbox, ok, run, seed

OLDEST = """
CREATE TABLE tickets (id INTEGER PRIMARY KEY AUTOINCREMENT,
  type TEXT NOT NULL CHECK(type IN ('epic','story','task','bug')), title TEXT NOT NULL,
  description TEXT DEFAULT '', status TEXT NOT NULL DEFAULT 'todo' CHECK(status IN ('todo','in_progress','blocked','done')),
  priority TEXT NOT NULL DEFAULT 'med', parent_id INTEGER REFERENCES tickets(id), tags TEXT DEFAULT '',
  created_at TEXT NOT NULL, updated_at TEXT NOT NULL);
INSERT INTO tickets (type, title, created_at, updated_at) VALUES ('epic', 'ancient one', '2025-01-01', '2025-01-01');
INSERT INTO tickets (type, title, parent_id, created_at, updated_at) VALUES ('task', 'ancient two', 1, '2025-01-01', '2025-01-01');
"""


def copies(sb):
    return sorted(p for p in sb.iterdir() if p.name.startswith("tix.db."))


def sql(path, script):
    c = sqlite3.connect(path)
    c.executescript(script)
    c.close()


# new and current databases: no copy
sb = make_sandbox()
k = seed(sb)
ok(sb, "list")
assert copies(sb) == [], copies(sb)

# a missing column: one copy, holding the old data in the old layout, as private as the original
os.chmod(sb / "tix.db", 0o640)
sql(sb / "tix.db", "DROP INDEX idx_tickets_blocked_on; ALTER TABLE tickets DROP COLUMN blocked_on;")
assert k in ok(sb, "list")
assert k in ok(sb, "list")
(copy,) = copies(sb)
assert stat.S_IMODE(copy.stat().st_mode) == 0o640
c = sqlite3.connect(copy)
assert "blocked_on" not in {r[1] for r in c.execute("PRAGMA table_info(tickets)")}
assert c.execute("SELECT ticket_key FROM tickets").fetchall() == [(k,)]
assert c.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
c.close()

# the oldest layout there is (no project, team, assignee, key) upgrades in one go, data intact
sb = make_sandbox()
sql(sb / "tix.db", OLDEST)
out = ok(sb, "list", "--tree")
assert "ancient one" in out and "└─" in out and "ancient two" in out, out
assert len(copies(sb)) == 1
ok(sb, "update", "2", "--type", "support", "--status", "on_staging")
assert run(sb, "project", "add", "P", "--folder", str(sb / "p"))[0] == 0
ok(sb, "add", "new", "--project", "P", "--model", "haiku", "--desc", CRITERIA)

# an upgrade that fails every time: old data untouched, still one copy
sb = make_sandbox()
sql(sb / "tix.db", OLDEST + "PRAGMA ignore_check_constraints = ON; INSERT INTO tickets (type, title, priority, created_at, updated_at) VALUES ('task', 'bad', 'nonsense', 'x', 'x');")
for _ in range(3):
    rc, out, err = run(sb, "list")
    assert rc != 0
assert len(copies(sb)) == 1, copies(sb)
c = sqlite3.connect(sb / "tix.db")
assert c.execute("SELECT COUNT(*) FROM tickets").fetchone()[0] == 3
c.close()

# no room for the copy: refuse, explain, change nothing
if os.geteuid() != 0:
    sb = make_sandbox()
    (sb / "ro").mkdir()
    db = sb / "ro" / "tix.db"
    sql(db, OLDEST)
    code = "import {m}; import sys; d = sys.modules[{m!r}]; d.DB_PATH = d.Path({p!r}); d._backup_before_migration(d.get_conn(), ['x'])"
    os.chmod(sb / "ro", 0o555)
    p = subprocess.run([PY, "-c", code.format(m="tix.db" if PACKAGE else "db", p=str(db))], cwd=sb, env=environ(sb), capture_output=True, text=True)
    os.chmod(sb / "ro", 0o755)
    assert p.returncode != 0 and "Nothing was changed" in p.stderr, p.stderr
    assert "on_staging" not in sqlite3.connect(db).execute("SELECT sql FROM sqlite_master WHERE name='tickets'").fetchone()[0]
print("ok: one backup before an upgrade, none otherwise")
