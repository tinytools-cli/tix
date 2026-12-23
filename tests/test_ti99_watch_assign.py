import sqlite3
from helpers import CRITERIA, make_sandbox, run, seed

sb = make_sandbox()
k = seed(sb)  # assigned to Alice
E = {"TIX_AGENT": "alice"}
def add(title, *extra, by="tester"):
    rc, out, err = run(sb, "add", title, "--project", "TT", "--model", "haiku", "--desc", CRITERIA, "--by", by, *extra)
    assert rc == 0, err
    return out.split()[1]

for n in ("alice", "bob", "carol", "dave"): run(sb, "inbox", n)  # drain

# assignment on update notifies the new assignee, with an explicit line
t = add("loose ticket")
run(sb, "update", t, "--assignee", "bob", "--by", "tester")
out = run(sb, "inbox", "bob")[1]
assert f"{t}" in out and "assigned to you" in out, out
assert "inbox empty" in run(sb, "inbox", "bob")[1]
# self-assignment is silent
t2 = add("self ticket")
run(sb, "update", t2, "--assignee", "carol", "--by", "carol")
assert "inbox empty" in run(sb, "inbox", "carol")[1]

# watch an epic: new children (even unassigned) appear; unwatched users see nothing
epic = add("the epic", "--type", "epic")
rc, out, err = run(sb, "watch", "--parent", epic, "--as", "Bob")
assert rc == 0 and "watching" in out, (out, err)
assert epic in run(sb, "watch", "--as", "bob")[1]
run(sb, "inbox", "bob")
c1 = add("child bug", "--parent", epic)
c2 = add("assigned child", "--parent", epic, "--assignee", "bob")
add("unrelated")
out = run(sb, "inbox", "bob")[1]
assert f"{c1}" in out and f"new child of {epic}" in out, out
assert c2 in out and out.count(c2) == 1, out   # no duplicate when assigned AND watched
assert "unrelated" not in out, out
assert "inbox empty" in run(sb, "inbox", "dave")[1]
# own creations are skipped
add("mine", "--parent", epic, by="bob")
assert "inbox empty" in run(sb, "inbox", "bob")[1]
# stop
assert "unwatched" in run(sb, "watch", "--parent", epic, "--stop", "--as", "bob")[1]
add("later child", "--parent", epic)
assert "inbox empty" in run(sb, "inbox", "bob")[1]
# idempotent migration: re-running init on the DB keeps the table
assert run(sb, "list")[0] == 0
assert sqlite3.connect(sb / "tix.db").execute("select count(*) from watches").fetchone()[0] == 0
print("ti99 ok")
