"""TI-121: done/in_prod with zero notes fails with the five-point template; --no-note-reason is logged."""
from helpers import CRITERIA, make_sandbox, run, seed

sb = make_sandbox()
k = seed(sb)
for st in ("done", "in_prod"):
    rc, out, err = run(sb, "update", k, "--status", st)
    assert rc != 0, st
    for s in ("What you actually did", "Where the output is", "What you found", "did NOT do", "Open questions", "--no-note-reason"):
        assert s in err, (s, err)
assert "status: todo" in run(sb, "show", k)[1]

assert run(sb, "update", k, "--status", "done", "--no-note-reason", "  ")[0] != 0  # blank reason is no reason
rc, out, err = run(sb, "update", k, "--status", "done", "--no-note-reason", "trivial dup")
assert rc == 0, err
shown = run(sb, "show", k)[1]
assert "status: done" in shown and "closed without note: trivial dup" in shown, shown

# with a note: closes as before, no flag needed
k2 = run(sb, "add", "second", "--project", "TT", "--model", "haiku", "--desc", CRITERIA)[1].split()[1]
assert run(sb, "note", "add", k2, "did the thing")[0] == 0
rc, out, err = run(sb, "update", k2, "--status", "in_prod")
assert rc == 0, err
# non-closing updates unaffected
k3 = run(sb, "add", "third", "--project", "TT", "--model", "haiku", "--desc", CRITERIA)[1].split()[1]
assert run(sb, "update", k3, "--status", "in_progress")[0] == 0
print("ok")
