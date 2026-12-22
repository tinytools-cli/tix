import sqlite3
from helpers import make_sandbox, run, seed

sb = make_sandbox()
k = seed(sb)

# --- migration: old-shape notes table (no kind/decided_by/channel) keeps its rows -------------
db = sb / "tix.db"
c = sqlite3.connect(db)
tid = c.execute("SELECT id FROM tickets WHERE ticket_key=?", (k,)).fetchone()[0]
c.executescript("""
CREATE TABLE notes_old (id INTEGER PRIMARY KEY AUTOINCREMENT, ticket_id INTEGER NOT NULL,
  author TEXT DEFAULT '', text TEXT NOT NULL, created_at TEXT NOT NULL);
DROP TABLE notes; ALTER TABLE notes_old RENAME TO notes;""")
c.execute("INSERT INTO notes (ticket_id, author, text, created_at) VALUES (?, 'bob', 'old note kept', '2026-01-01T00:00:00+00:00')", (tid,))
c.commit(); c.close()
rc, out, err = run(sb, "note", "list", k)           # init_db migrates
assert rc == 0 and "old note kept" in out and "DECISION" not in out, (out, err)
rc, out, err = run(sb, "note", "list", k)           # idempotent second run
assert rc == 0 and out.count("old note kept") == 1, (out, err)
c = sqlite3.connect(db)
assert c.execute("SELECT kind FROM notes WHERE text='old note kept'").fetchone()[0] == "note"
c.close()

# --- add decisions -----------------------------------------------------------------------------
rc, out, err = run(sb, "note", "add", k, "1 Same rule", "--decision", "--by", "Carol", "--channel", "chat:4821")
assert rc == 0 and "decision added" in out, (out, err)
rc, out, err = run(sb, "note", "add", k, "Go all", "--decision", "--by", "Carol")
assert rc == 0, err

# --decision needs --by; --by without --decision rejected; nothing written
n_before = run(sb, "note", "list", k)[1]
assert run(sb, "note", "add", k, "x y", "--decision")[0] != 0
assert run(sb, "note", "add", k, "x y", "--by", "G")[0] != 0
assert run(sb, "note", "list", k)[1] == n_before

# flag-looking words in body still work with --decision
rc, out, err = run(sb, "note", "add", k, "use --folder and --key please", "--decision", "--by", "Carol")
assert rc == 0 and "decision added" in out, (out, err)

# stdin with --decision, verbatim
body = "ship it `now` $5 \"q\"\n--flag line"
rc, out, err = run(sb, "note", "add", k, "-", "--decision", "--by", "Carol", "--channel", "chat:9", stdin=body + "\n")
assert rc == 0, (out, err)

# regular note unaffected
assert run(sb, "note", "add", k, "plain note about Same rule")[0] == 0

# --- decisions listing ---------------------------------------------------------------------
rc, out, err = run(sb, "decisions")
assert rc == 0, err
lines = out.splitlines()
assert "plain note" not in out and "old note" not in out
assert body.splitlines()[0] in out and "chat:9" in out
assert out.index("ship it") < out.index("1 Same rule")        # newest first
assert "Carol" in out and k in out and "chat:4821" in out

assert "1 Same rule" in run(sb, "decisions", "--search", "SAME RULE")[1]      # case-insensitive
assert "Go all" not in run(sb, "decisions", "--search", "same rule")[1]
assert "no decisions" in run(sb, "decisions", "--search", "zzzz")[1]
assert "Go all" in run(sb, "decisions", "--project", "TT")[1]
assert "Go all" in run(sb, "decisions", "--project", "Test Proj")[1]
assert "no decisions" in run(sb, "decisions", "--project", "NOPE")[1]
ny = run(sb, "decisions", env={"TIX_TZ": "America/New_York"})[1]
assert "-04:00]" in ny or "-05:00]" in ny, ny

# show + note list mark decisions
shown = run(sb, "show", k)[1]
assert "[DECISION by Carol via chat:4821] 1 Same rule" in shown, shown
assert "[DECISION" not in [l for l in shown.splitlines() if "plain note" in l][0]
assert "[DECISION by Carol" in run(sb, "note", "list", k)[1]
print("ti100 ok")
