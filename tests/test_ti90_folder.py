from helpers import make_sandbox, run, seed

sb = make_sandbox()
seed(sb)
new = sb / "moved"

rc, out, err = run(sb, "project", "set-folder", "TT", str(new))
assert rc == 0 and str(new) in out and new.is_dir(), (out, err)
assert str(new) in run(sb, "projects")[1]

# by name too, and --no-create leaves the dir absent -> listing flags it
gone = sb / "gone"
rc, out, err = run(sb, "project", "set-folder", "test proj", str(gone), "--no-create")
assert rc == 0 and not gone.exists(), (out, err)
assert "MISSING" in [l for l in run(sb, "projects")[1].splitlines() if l.startswith("TT")][0]

# errors: unknown project, relative path -- and nothing changes
assert run(sb, "project", "set-folder", "NOPE", str(new))[0] != 0
assert run(sb, "project", "set-folder", "TT", "relative/dir")[0] != 0
assert str(gone) in run(sb, "projects")[1]
print("ti90 ok")
