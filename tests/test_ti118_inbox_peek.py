"""TI-118: `tix inbox --peek [--since ID] [--json]` -- same set as inbox, consumes nothing."""
import json
import sqlite3
from helpers import CRITERIA, load, make_sandbox, run, seed

sb = make_sandbox()
k = seed(sb)  # assigned to Alice
db = sb / "tix.db"
for n in ("alice", "bob"): run(sb, "inbox", n)  # drain

def wm():
    c = sqlite3.connect(db)
    r = c.execute("select assignee,last_event_id,last_note_id from inbox_watermarks order by assignee").fetchall()
    c.close(); return r

def note(key, text, by):
    rc, out, err = run(sb, "note", "add", key, text, "--author", by)
    assert rc == 0, (out, err)

note(k, "plain note from bob", "bob")
note(k, "my own note", "alice")           # own: excluded
note(k, "hey @alice and @bob look", "carol")
t2 = run(sb, "add", "other", "--project", "TT", "--model", "haiku", "--desc", CRITERIA, "--assignee", "Dave", "--by", "tester")[1].split()[1]
note(t2, "ping @alice on dave's ticket", "bob")  # mention on someone else's ticket

before = wm()
rc, out, err = run(sb, "inbox", "alice", "--peek")
assert rc == 0, err
assert out.splitlines()[0].startswith("3 unread"), out
assert k in out and t2 in out, out
# peek is repeatable and consumed nothing
assert run(sb, "inbox", "alice", "--peek")[1] == out
assert wm() == before, (before, wm())

rc, out, err = run(sb, "inbox", "alice", "--peek", "--json")
j = json.loads(out)
assert j["count"] == 3 and j["assignee"] == "alice", j
notes = [i for i in j["items"] if i["kind"] == "note"]
assert len(notes) == 3
for i in notes:
    assert {"id", "ticket_key", "author", "ticket_assignee", "mentioned", "created_at"} <= set(i), i
assert [i["author"] for i in notes] == ["bob", "carol", "bob"], notes
assert [i["mentioned"] for i in notes] == [False, False, True], notes
assert notes[2]["ticket_assignee"].lower() == "dave" and notes[2]["mentioned"] is True
assert j["max_note_id"] == notes[-1]["id"]
assert wm() == before

# --since: notes only, id > ID
mid = notes[0]["id"]
j2 = json.loads(run(sb, "inbox", "alice", "--peek", "--json", "--since", str(mid))[1])
assert [i["id"] for i in j2["items"]] == [i["id"] for i in notes[1:]], j2
assert all(i["kind"] == "note" for i in j2["items"])
j3 = json.loads(run(sb, "inbox", "alice", "--peek", "--json", "--since", str(j["max_note_id"]))[1])
assert j3["count"] == 0 and j3["items"] == []
assert "0 unread" in run(sb, "inbox", "alice", "--peek", "--since", "999999999")[1]
assert wm() == before

# the peek set equals the real inbox set (same ticket keys), and the real inbox still has it
real = run(sb, "inbox", "alice")[1]
assert k in real and t2 in real and "plain note from bob" in real, real
assert "inbox empty" in run(sb, "inbox", "alice")[1]
# after consumption peek is empty; bob unaffected by alice's read
assert "0 unread" in run(sb, "inbox", "alice", "--peek")[1]
assert json.loads(run(sb, "inbox", "bob", "--peek", "--json")[1])["count"] >= 1

# --since/--json without --peek is refused (and consumes nothing)
rc, out, err = run(sb, "inbox", "bob", "--json")
assert rc != 0 and "--peek" in err
assert json.loads(run(sb, "inbox", "bob", "--peek", "--json")[1])["count"] >= 1

# read-only: db.py peek path cannot write even if asked to
tdb = load(sb, "db")
c = tdb.get_conn_ro()
try:
    c.execute("insert into inbox_watermarks(assignee,last_event_id,last_note_id) values('x',0,0)")
    raise SystemExit("ro connection allowed a write")
except sqlite3.OperationalError:
    pass
c.close()
print("ok ti118")
