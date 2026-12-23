"""TI-131: deleting a ticket keeps who, when and everything on it; needs a name; keys are not reused."""
import sqlite3
from helpers import CRITERIA, Server, add, make_sandbox, ok, run, seed

sb = make_sandbox()
epic = seed(sb)
key = add(sb, "doomed", "--parent", epic, "--desc", "why it existed\n\n" + CRITERIA, "--assignee", "bob")
ok(sb, "note", "add", key, "found the cause")
ok(sb, "update", key, "--status", "in_progress")
ok(sb, "watch", "--parent", key, "--as", "carol")

# a name is required, and nothing happens without one
for env in ({"TIX_AGENT": ""}, {"TIX_AGENT": "  "}):
    rc, out, err = run(sb, "rm", key, env=env)
    assert rc == 1 and "--by" in err, (rc, out, err)
assert run(sb, "rm", key, "--by", "")[0] == 1
ok(sb, "show", key)
assert run(sb, "rm")[0] == 2 and run(sb, "rm", key, "--list")[0] == 2
assert "no deleted tickets" in ok(sb, "rm", "--list")

assert key in ok(sb, "rm", key, "--by", "Dana", env={"TIX_AGENT": ""})

# scripts still see a missing ticket; people are told where it went
for args in (("show", key), ("update", key, "--title", "x"), ("rm", key), ("note", "add", key, "some text")):
    rc, out, err = run(sb, *args)
    assert rc == 1 and not out and f"no such ticket '{key}'" in err and "Dana" in err, (args, rc, out, err)
assert "doomed" not in ok(sb, "list") and ok(sb, "search", "doomed").strip() == "no matches"

record = ok(sb, "show", "--deleted", key.lower())
for part in ("DELETED by Dana on 20", f"ticket_key: {key}", "description: why it existed", f"parent_key: {epic}",
             "assignee: bob", "(tester) found the cause", "status: todo -> in_progress", "history:", "created"):
    assert part in record, (part, record)
assert f"{key}" in ok(sb, "rm", "--list") and "deleted by Dana: doomed" in ok(sb, "rm", "--list")
rc, out, err = run(sb, "show", "--deleted", epic)
assert rc == 1 and "no deleted ticket" in err

# the newest key and id are not given out again
con = sqlite3.connect(sb / "tix.db")
old_id = con.execute("SELECT ticket_id FROM deleted_tickets").fetchone()[0]
assert '"carol"' in con.execute("SELECT record FROM deleted_tickets").fetchone()[0]
again = add(sb, "next")
assert again != key and int(again.split("-")[1]) == int(key.split("-")[1]) + 1
assert con.execute("SELECT id FROM tickets WHERE ticket_key = ?", (again,)).fetchone()[0] > old_id
assert "DELETED by Dana" in ok(sb, "show", "--deleted", str(old_id))

# a refused delete leaves no record; the web page's deletes are recorded too
child = add(sb, "child", "--parent", again)
with Server(sb) as web:
    assert web.request("DELETE", f"/api/tickets/{again}")[0] == 409
    assert web.request("DELETE", f"/api/tickets/{child}")[0] == 200
    assert web.request("GET", f"/api/tickets/{child}")[0] == 404
assert "DELETED by web on" in ok(sb, "show", "--deleted", child)
assert len(ok(sb, "rm", "--list").splitlines()) == 2
assert len(ok(sb, "rm", "--list", env={"TIX_LIMIT": "1"}).splitlines()) == 1
assert len(ok(sb, "rm", "--list", "--all", env={"TIX_LIMIT": "1"}).splitlines()) == 2

# A database from before this table gains it and nothing else changes: same other tables, no upgrade copy
def tables():
    return dict(con.execute("SELECT name, sql FROM sqlite_master WHERE type = 'table'"))
con.execute("DROP TABLE deleted_tickets")
con.commit()
before = tables()
ok(sb, "list")
after = tables()
assert after.pop("deleted_tickets") and after == before
assert not list(sb.glob("*.pre-migration-*"))
print("ok: deleted tickets keep a record, need a name, and never share a key")
