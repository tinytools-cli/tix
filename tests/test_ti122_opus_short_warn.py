"""TI-122: opus on a short description warns on add/update, never blocks."""
from helpers import CRITERIA, make_sandbox, run, seed

W = "opus declared on a short ticket"
sb = make_sandbox()
k = seed(sb)
rc, out, err = run(sb, "add", "x", "--project", "TT", "--model", "opus", "--desc", "short\n\nDone when: ok")
assert rc == 0 and W in err, (rc, err)
rc, out, err = run(sb, "add", "x", "--project", "TT", "--model", "opus", "--desc", "y" * 250 + "\n\n" + CRITERIA)
assert rc == 0 and W not in err, err
rc, out, err = run(sb, "add", "x", "--project", "TT", "--model", "sonnet", "--desc", "short\n\nDone when: ok")
assert rc == 0 and W not in err, err
rc, out, err = run(sb, "update", k, "--model", "opus")
assert rc == 0 and W in err, (rc, err)
rc, out, err = run(sb, "update", k, "--model", "opus", "--desc", "z" * 250)
assert rc == 0 and W not in err, err
rc, out, err = run(sb, "update", k, "--priority", "low")  # model not declared in this update
assert W not in err
print("ok")
