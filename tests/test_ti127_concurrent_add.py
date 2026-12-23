"""TI-127: simultaneous `tix add` to one project must all succeed with distinct, gapless keys."""
import sys
from concurrent.futures import ThreadPoolExecutor
from helpers import CRITERIA, make_sandbox, run, seed

N = 30
sb = make_sandbox()
seed(sb)  # TT-1


def add(i):
    return run(sb, "add", f"parallel {i}", "--project", "TT", "--model", "haiku", "--desc", CRITERIA, "--type", "support")


def race(fn, what):
    with ThreadPoolExecutor(max_workers=N) as ex:
        results = list(ex.map(fn, range(N)))
    bad = [err.strip().splitlines()[-1] for rc, _, err in results if rc != 0]
    if bad:
        print(f"FAIL: {len(bad)}/{N} concurrent {what} failed; first: {bad[0]}")
        sys.exit(1)
    return results


keys = {out.split()[1] for _, out, _ in race(add, "`tix add`")}
assert keys == {f"TT-{n}" for n in range(2, N + 2)}, sorted(keys)

# Same read-then-write shape: project keys are derived from the ones already taken.
race(lambda i: run(sb, "project", "add", f"Same Prefix {i}", "--folder", str(sb / f"p{i}")), "`tix project add`")
print(f"ok: {N} concurrent adds got {N} distinct keys, {N} concurrent project adds too")
