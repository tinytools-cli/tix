"""TI-127: the CLI prints one clean line, not a traceback, when the database refuses a change."""
from helpers import CRITERIA, make_sandbox, run, seed

sb = make_sandbox()
epic = seed(sb)
base = ("--project", "TT", "--model", "haiku", "--desc", CRITERIA, "--type", "support")
rc, out, err = run(sb, "add", "child", "--parent", epic, *base)
child = out.split()[1]

for args, reason in (
    (("rm", epic), child),
    (("add", "x", "--parent", "99999", *base), "no such ticket '99999'"),
    (("update", epic, "--parent", "99999"), "no such ticket '99999'"),
):
    rc, out, err = run(sb, *args)
    assert rc == 1 and "Traceback" not in err and reason in err, (args, rc, out, err[-300:])
assert run(sb, "show", epic)[0] == 0, "refused delete must keep the ticket"
assert run(sb, "rm", child)[0] == 0 and run(sb, "rm", epic)[0] == 0
print("ok: refused rm/add/update print a clean error")
