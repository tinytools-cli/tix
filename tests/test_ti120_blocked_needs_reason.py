"""TI-120: status blocked needs --blocked-on (add and update); `list --blocked-on ''` lists blocked tickets missing one."""
from helpers import CRITERIA, make_sandbox, run, seed

sb = make_sandbox()
k = seed(sb)

rc, out, err = run(sb, "update", k, "--status", "blocked")
assert rc != 0 and "--blocked-on" in err, (rc, out, err)
assert run(sb, "show", k)[1].count("status: todo") == 1
rc, out, err = run(sb, "update", k, "--status", "blocked", "--blocked-on", "")
assert rc != 0, (out, err)
rc, out, err = run(sb, "update", k, "--status", "blocked", "--blocked-on", "carol")
assert rc == 0, err
# already-set blocked_on counts
run(sb, "update", k, "--status", "todo")
rc, out, err = run(sb, "update", k, "--status", "blocked")
assert rc == 0, err

# add
rc, out, err = run(sb, "add", "b1", "--project", "TT", "--model", "haiku", "--desc", CRITERIA, "--status", "blocked")
assert rc != 0 and "--blocked-on" in err, (out, err)
rc, out, err = run(sb, "add", "b2", "--project", "TT", "--model", "haiku", "--desc", CRITERIA, "--status", "blocked", "--blocked-on", "NS-3")
assert rc == 0, err

# legacy blocked ticket (no reason) is untouched and listed by --blocked-on ''
import sqlite3
c = sqlite3.connect(sb / "tix.db")
c.execute("UPDATE tickets SET blocked_on='' , status='blocked' WHERE ticket_key=?", (k,)); c.commit(); c.close()
rc, out, err = run(sb, "list", "--blocked-on", "")
assert rc == 0 and k in out, (out, err)
assert "1 blocked ticket(s) with no --blocked-on" in err, err
assert "b2" not in out
# other ticket edits on the legacy blocked ticket still work
assert run(sb, "update", k, "--priority", "high")[0] == 0
print("ok")
