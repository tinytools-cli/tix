"""TI-128: parent loops, clearing links, unknown numeric ids, '-' as stdin, closing/blocked rules."""
import sqlite3
from helpers import CRITERIA, add, field, load, make_sandbox, ok, run, seed

sb = make_sandbox()
a = seed(sb)
b = add(sb, "b", "--parent", a)
c = add(sb, "c", "--parent", b)


def refused(*args, says, stdin=None):
    rc, out, err = run(sb, *args, stdin=stdin)
    assert rc != 0 and says in err and "Traceback" not in err, (args, rc, out, err[-400:])


# 2.2 loops
refused("update", a, "--parent", a, says="its own parent")
refused("update", a, "--parent", b, says="loop")
refused("update", a, "--parent", c, says="loop")
assert field(sb, a, "parent_key") == "None"
ok(sb, "update", c, "--parent", a)  # moving within the tree is fine
ok(sb, "update", c, "--parent", b)

# a loop already in the data: still listed, once each, and can be repaired
x, y = add(sb, "x"), add(sb, "y")
con = sqlite3.connect(sb / "tix.db")
con.execute("UPDATE tickets SET parent_id = (SELECT id FROM tickets WHERE ticket_key = ?) WHERE ticket_key = ?", (y, x))
con.execute("UPDATE tickets SET parent_id = (SELECT id FROM tickets WHERE ticket_key = ?) WHERE ticket_key = ?", (x, y))
con.commit()
tree = ok(sb, "list", "--tree")
for key in (a, b, c, x, y):
    assert sum(key in line.split()[:2] for line in tree.splitlines()) == 1, (key, tree)
ok(sb, "update", add(sb, "z"), "--parent", x)  # walking up into the old loop ends

# 2.3 clearing
ok(sb, "update", x, "--parent", "")
assert field(sb, x, "parent_key") == "None"
ok(sb, "update", x, "--blocked-by", a)
ok(sb, "update", x, "--blocked-by", "")
assert field(sb, x, "blocked_by_key") == "None"

# 2.4 numeric ids
ok(sb, "show", "1")
for args in (("show",), ("rm",), ("update", "--title", "t"), ("note", "add", "text here"), ("note", "list")):
    for bad in ("99999", "9" * 30, "²"):
        cmd = {"update": ("update", bad, "--title", "t"), "note": ("note", args[1] if len(args) > 1 else "", bad) + args[2:]}.get(args[0], (args[0], bad))
        refused(*cmd, says=f"no such ticket '{bad}'")

# 2.5 stdin
body = "line `one` $5\nline two"
ok(sb, "update", a, "--desc", "-", stdin=body + "\n")
assert f"description: {body}\nstatus:" in ok(sb, "show", a)
key = ok(sb, "add", "from stdin", "--project", "TT", "--model", "haiku", "--desc", "-", stdin=body + "\n" + CRITERIA).split()[1]
assert f"description: {body}\n{CRITERIA}\nstatus:" in ok(sb, "show", key)
refused("update", a, "--desc", "-", says="empty", stdin="")
assert body in ok(sb, "show", a), "empty stdin must not blank the description"

# 2.6 closing and blocked rules
base = ("--project", "TT", "--model", "haiku", "--type", "support", "--desc", CRITERIA)
for status in ("done", "in_prod"):
    refused("add", "x", *base, "--status", status, says="--no-note-reason")
key = ok(sb, "add", "imported", *base, "--status", "done", "--no-note-reason", "history import").split()[1]
assert "closed without note: history import" in ok(sb, "note", "list", key)
key = add(sb, "waits", "--status", "blocked", "--blocked-on", "carol")
refused("update", key, "--blocked-on", "", says="--blocked-on")
assert field(sb, key, "blocked_on") == "carol"
ok(sb, "update", key, "--blocked-on", "", "--status", "todo")
refused("update", key, "--status", "done", "--title", "half", says="did NOT do")
assert field(sb, key, "title") == "waits", "a refused update must change nothing"

# the same rules for anything that calls db.py directly
db = load(sb, "db")
tid = db.resolve_ticket_id(key)
for call, error in (
    (lambda: db.update_ticket(tid, status="done"), db.NeedsNote),
    (lambda: db.update_ticket(tid, status="blocked"), db.NeedsBlockedOn),
    (lambda: db.add_ticket("task", "t", status="done", project="TT", model="haiku", description=CRITERIA), db.NeedsNote),
    (lambda: db.add_ticket("task", "t", status="blocked", project="TT", model="haiku", description=CRITERIA), db.NeedsBlockedOn),
    (lambda: db.update_ticket(999999, title="t"), db.TixError),
):
    try:
        call()
    except error:
        continue
    raise AssertionError(f"not refused: {error}")

# tickets that broke a rule before it existed can still be edited
con.execute("UPDATE tickets SET status = 'done' WHERE ticket_key = ?", (key,))
con.commit()
ok(sb, "update", key, "--priority", "low")
ok(sb, "update", key, "--status", "in_prod")
print("ok: loops refused, links clear, unknown ids and '-' handled, closing rules hold everywhere")
