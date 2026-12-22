from helpers import make_sandbox, run, seed

sb = make_sandbox()
k = seed(sb)
body = "ran `git log` cost $5 and $(whoami) \"quoted\" 'single'\n--flag-ish line\nlast line"
rc, out, err = run(sb, "note", "add", k, "-", stdin=body + "\n")
assert rc == 0 and "note added" in out, (out, err)
listed = run(sb, "note", "list", k)[1]
assert body in listed, listed          # verbatim, trailing newline trimmed
assert listed.count("last line") == 1

# empty stdin: error, nothing written
before = run(sb, "note", "list", k)[1]
rc, out, err = run(sb, "note", "add", k, "-", stdin="")
assert rc != 0 and run(sb, "note", "list", k)[1] == before

# help documents the heredoc pattern
h = run(sb, "note", "add", "--help")[1]
assert "<<'EOF'" in h and "stdin" in h
print("ti102c ok")
