import sqlite3
from helpers import ROOT, make_sandbox, run, seed

sb = make_sandbox()
k = seed(sb)  # created with --assignee Alice

# filter is case-insensitive in every spelling
for spelling in ("alice", "Alice", "ALICE"):
    rc, out, err = run(sb, "list", "--assignee", spelling, "--project", "TT")
    assert rc == 0 and k in out, (spelling, out, err)
rc, out, _ = run(sb, "activity", "--assignee", "aLiCe", "--project", "TT")
assert "seed ticket" in out, out

# assign on update: stored canonical lowercase, trimmed
run(sb, "update", k, "--assignee", " Bob ")
db = sqlite3.connect(sb / "tix.db")
assert db.execute("select assignee from tickets where ticket_key=?", (k,)).fetchone()[0] == "bob"
assert db.execute("select assignee from tickets where ticket_key=?", (k,)).fetchone()[0] == "bob"
assert k in run(sb, "list", "--assignee", "BOB")[1]
# clearing still works
run(sb, "update", k, "--assignee", "")
assert db.execute("select assignee from tickets where ticket_key=?", (k,)).fetchone()[0] == ""

# migration script folds legacy mixed-case rows (applied to the COPY only)
db.execute("update tickets set assignee='Carol' where ticket_key=?", (k,))
db.commit()
script = ROOT / "scripts" / "migrate-lowercase-assignees.sql"  # not shipped in every copy of tix
if script.exists():
    db.executescript(script.read_text())
    assert db.execute("select count(*) from tickets where assignee != lower(trim(assignee))").fetchone()[0] == 0
    assert db.execute("select assignee from tickets where ticket_key=?", (k,)).fetchone()[0] == "carol"
print("ti76 ok")
