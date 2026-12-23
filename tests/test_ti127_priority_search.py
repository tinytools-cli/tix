"""TI-127: priority order is urgent, high, med, low; search ANDs its words, literally."""
from helpers import CRITERIA, make_sandbox, run, seed

sb = make_sandbox()
seed(sb)


def add(title, *extra):
    rc, out, err = run(sb, "add", title, "--project", "TT", "--model", "haiku", "--desc", CRITERIA, "--type", "support", *extra)
    assert rc == 0, err
    return out.split()[1]


def keys(*args):
    rc, out, err = run(sb, *args)
    assert rc == 0, err
    return [l.split()[0] for l in out.splitlines() if l.startswith("TT-")]


failures = []


def check(what, got, want):
    if got != want:
        failures.append(f"{what}: got {got}, want {want}")


by_prio = {p: add(f"sorting {p}", "--priority", p, "--assignee", "sorter") for p in ("low", "high", "urgent", "med")}
want = [by_prio[p] for p in ("urgent", "high", "med", "low")]
check("list order", keys("list", "--assignee", "sorter"), want)
check("list --tree order", keys("list", "--tree", "--assignee", "sorter"), want)
check("search order", keys("search", "sorting"), want)

a = add("Refund from the vendor for hosting", "--desc", "invoice Ñandú\n\n" + CRITERIA)
b = add("vendor refund: exact phrase")
c = add("100% done with snake_case")
d = add("100 done with snakeXcase")
rc, _, err = run(sb, "note", "add", a, "chase accounting")
assert rc == 0, err
check("any order", keys("search", "vendor refund"), [a, b])
check("case-insensitive", keys("search", "VENDOR Hosting"), [a])
check("case-insensitive, accented", keys("search", "ñANDÚ"), [a])
check("words across title, description and note", keys("search", "hosting invoice accounting"), [a])
check("every word is required", keys("search", "vendor nonexistentword"), [])
check("quoted phrase", keys("search", '"vendor refund"'), [b])
check("quoted phrase plus word", keys("search", 'exact "vendor refund"'), [b])
check("% is literal", keys("search", "100%"), [c])
check("_ is literal", keys("search", "snake_case"), [c])
check("stray quote is literal", keys("search", 'vendor "'), [])
assert not failures, "\n  " + "\n  ".join(failures)
print("ok: priority order; search matches all words, literally, any order")
