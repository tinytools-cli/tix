"""TI-112 (proposal 1): add of story/task/bug warns when no Acceptance Criteria / done-when; never blocks (switch in cli.py)."""
from helpers import code_dir, make_sandbox, run, seed

W = "Acceptance Criteria"
sb = make_sandbox()
seed(sb)

def add(*a):
    return run(sb, "add", "t", "--project", "TT", "--model", "haiku", *a)

for ty in ("story", "task", "bug"):
    rc, out, err = add("--type", ty, "--desc", "no criteria")
    assert rc == 0 and "warning" in err and W in err, (ty, rc, err)
for ty in ("epic", "support"):
    assert "warning" not in add("--type", ty, "--desc", "x")[2], ty
assert "warning" not in add("--desc", "x\n\n## Acceptance Criteria\n- works")[2]
assert "warning" not in add("--desc", "x\n\nDone when: the thing works")[2]
assert "warning" not in add("--desc", "x\n- done-when: the thing works")[2]
assert "warning" in add("--desc", "we are not done whenever")[2]
# the single switch
import re
cli = code_dir(sb) / "cli.py"
src = cli.read_text()
assert re.search(r"^AC_MISSING_IS_ERROR = False$", src, re.M)
cli.write_text(src.replace("AC_MISSING_IS_ERROR = False", "AC_MISSING_IS_ERROR = True"))
rc, out, err = add("--desc", "nothing")
assert rc != 0 and "error" in err, (rc, err)
print("ok")
