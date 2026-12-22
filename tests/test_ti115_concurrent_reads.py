"""TI-115: many concurrent read-only CLI starts must not hit 'database is locked'."""
import sys
from concurrent.futures import ThreadPoolExecutor
from helpers import make_sandbox, run, seed

sb = make_sandbox()
seed(sb)
run(sb, "list")  # settle any one-time backfill/migration before the race

with ThreadPoolExecutor(max_workers=40) as ex:
    results = list(ex.map(lambda _: run(sb, "list"), range(40)))
bad = [(rc, err) for rc, out, err in results if rc != 0 or "locked" in err]
if bad:
    print(f"FAIL: {len(bad)}/40 concurrent `tix list` failed; first: {bad[0]}")
    sys.exit(1)
print("ok: 40 concurrent read-only starts, no lock errors")
