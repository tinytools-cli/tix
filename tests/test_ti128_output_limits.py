"""TI-128: list/search/inbox print a bounded amount and say what is left; pipes get the whole list;
no model nudge; short --help."""
import os
import pty
import subprocess
from helpers import CRITERIA, CLI, environ, load, make_sandbox, ok, run, seed

sb = make_sandbox()
k = seed(sb)
db = load(sb, "db")
for i in range(69):
    db.add_ticket("support", f"bulk {i}", project="TT", model="haiku", description=CRITERIA)


def rows(text):
    return [l for l in text.splitlines() if l.startswith("TT-")]


def shell(*args, to="file", **env):
    """Run the CLI with stdout going to a file or a terminal; returns (stdout rows, stderr)."""
    if to == "file":
        with open(sb / "out", "w+") as f:
            p = subprocess.run([*CLI, *args], env=environ(sb, env), cwd=sb, stdout=f, stderr=subprocess.PIPE, text=True)
        return rows((sb / "out").read_text()), p.stderr
    master, slave = pty.openpty()
    p = subprocess.Popen([*CLI, *args], env=environ(sb, env), cwd=sb, stdout=slave, stderr=subprocess.PIPE, text=True)
    os.close(slave)
    out = b""
    try:
        while chunk := os.read(master, 65536):
            out += chunk
    except OSError:  # Linux: the terminal closed
        pass
    os.close(master)
    return rows(out.decode()), p.communicate()[1]


# list: complete for scripts, bounded for a reader
for env in ({}, {"CLAUDECODE": "1"}):
    rc, out, err = run(sb, "list", env=env)
    assert len(rows(out)) == 70 and err == "", (env, len(rows(out)), err)
assert len(shell("list")[0]) == 70  # `tix list > file` outside an agent
for got, err in (shell("list", CLAUDECODE="1"), shell("list", "--tree", CLAUDECODE="1"), shell("list", to="tty")):
    assert len(got) == 50 and "20 more, use `tix list --all`" in err, (len(got), err)
got, err = shell("list", "--all", to="tty")
assert len(got) == 70 and err == "", err
assert len(rows(ok(sb, "list", env={"TIX_LIMIT": "5"}))) == 5
assert len(shell("list", CLAUDECODE="1", TIX_LIMIT="0")[0]) == 70

# search: always bounded
rc, out, err = run(sb, "search", "bulk")
assert len(rows(out)) == 50 and "19 more, use `tix search --all`" in err, (len(rows(out)), err)
assert len(rows(ok(sb, "search", "--all", "bulk"))) == 69
assert run(sb, "search", "bulk 68")[2] == ""

# the limit never drops open work in favour of closed tickets
for i in range(60):
    db.add_ticket("support", f"crowd old {i}", project="TT", model="haiku", description=CRITERIA, priority="urgent", status="done", no_note_reason="seed")
db.add_ticket("support", "crowd still open", project="TT", model="haiku", description=CRITERIA, priority="urgent")
for got, _ in (shell("list", CLAUDECODE="1"), shell("list", "--tree", CLAUDECODE="1")):
    assert len(got) == 50 and any("crowd still open" in r for r in got), got[-3:]
got = rows(ok(sb, "search", "crowd"))
assert len(got) == 50 and any("crowd still open" in r for r in got), got[-3:]

# inbox: 50 oldest, the rest stays unread; nothing skipped, nothing repeated
ok(sb, "inbox", "alice")
tid = db.resolve_ticket_id(k)
for i in range(120):
    # some notes backdated: order must still leave a clean remainder
    db.add_note(tid, f"<n{i}>", author="bob", created_at="2020-01-01T00:00:00+00:00" if i % 7 == 0 else None)
    if i % 10 == 0:
        db.update_ticket(tid, by="bob", title=f"title {i}")
reads, lefts = [], []
for _ in range(4):
    rc, out, err = run(sb, "inbox", "alice")
    reads.append(out)
    lefts.append(err.split(" more")[0] if "more, use" in err else "")
assert lefts == ["82", "32", "", ""], lefts
assert "inbox empty" in reads[3]
assert [("".join(reads)).count(f"<n{i}>") for i in range(120)] == [1] * 120

# 5.3 long texts
ok(sb, "update", k, "--desc", "x" * 40000, "--by", "bob")
ok(sb, "update", k, "--append-desc", "y" * 118, "--by", "bob")
ok(sb, "note", "add", k, "w" * 3000, "--author", "bob")
out = ok(sb, "inbox", "alice")
assert f"description changed (bob) (+{40000 - len(CRITERIA)} chars)" in out and "(+120 chars)" in out, out[:300]
assert "(+2500 chars)" in out and len(out) < 1500, len(out)
ok(sb, "note", "add", k, "w" * 3000, "--author", "bob")
assert "w" * 3000 in ok(sb, "inbox", "alice", "--all")

# 5.5 no model nudge, anywhere
for args in (("show", k), ("update", k, "--status", "in_progress"), ("add", "n", "--project", "TT", "--model", "opus", "--type", "support", "--desc", "z" * 250 + "\n\n" + CRITERIA)):
    rc, out, err = run(sb, *args)
    assert rc == 0 and err == "", err
# 5.6 help stays short but says what an agent needs
h = ok(sb, "--help")
assert len(h) < 3600, len(h)
for s in ("--project", "--model", "--blocked-on", "--no-note-reason", "TIX_AGENT", "TIX_LIMIT", "CONVENTIONS.md"):
    assert s in h, s
print("ok: output bounded for readers, complete for pipes; inbox pages without loss")
