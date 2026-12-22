from helpers import make_sandbox, run, seed

sb = make_sandbox()
k = seed(sb)

def notes():
    return run(sb, "note", "list", k)[1]

# body that CONTAINS flag-looking lines: success message, exactly one note
body = "did the thing\n--folder is required\n--key x"
rc, out, err = run(sb, "note", "add", k, body)
assert rc == 0 and "note added" in out and "error" not in (out + err).lower(), (rc, out, err)
assert notes().count("--folder is required") == 1

# body that STARTS with a flag-looking phrase: stored as note text, success
rc, out, err = run(sb, "note", "add", k, "--folder starts the note")
assert rc == 0 and "note added" in out, (rc, out, err)
assert notes().count("--folder starts the note") == 1

# a lone mistyped option is a real error and writes NOTHING
before = notes()
rc, out, err = run(sb, "note", "add", k, "--auther")
assert rc != 0 and "note added" not in out and notes() == before, (rc, out, err)

# empty text is an error and writes nothing
rc, out, err = run(sb, "note", "add", k, "   ")
assert rc != 0 and notes() == before

# missing ticket: error, nothing written
rc, out, err = run(sb, "note", "add", "TT-999", "hello there")
assert rc != 0 and "note added" not in out
print("ti91 ok")
