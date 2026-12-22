from helpers import make_sandbox, run, seed

sb = make_sandbox()
k = seed(sb)
def desc():
    return [l for l in run(sb, "show", k)[1].split("\n\nnotes:")[0].split("\nstatus:")[0].split("description: ", 1)[1:]][0]

run(sb, "update", k, "--desc", "first")
assert desc() == "first", desc()
rc, out, err = run(sb, "update", k, "--append-desc", "second")
assert rc == 0, err
assert desc() == "first\n\nsecond", repr(desc())
rc, out, err = run(sb, "update", k, "--append-desc", "-", stdin="third `x` $5\n")
assert rc == 0 and desc() == "first\n\nsecond\n\nthird `x` $5", repr(desc())
# --desc still replaces
run(sb, "update", k, "--desc", "fresh")
assert desc() == "fresh"
# both together / empty append: error, unchanged
assert run(sb, "update", k, "--desc", "a", "--append-desc", "b")[0] != 0
assert run(sb, "update", k, "--append-desc", "  ")[0] != 0
assert desc() == "fresh"
print("ti102b ok")
