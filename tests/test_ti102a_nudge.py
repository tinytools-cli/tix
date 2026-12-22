import os, pty, subprocess
from helpers import CLI, environ, make_sandbox, run, seed

sb = make_sandbox()
k = seed(sb)  # assigned to alice; a note by someone else lands in alice's inbox
run(sb, "note", "add", k, "ping for alice", "--author", "bob")
ENV = {"TIX_AGENT": "alice"}
MARK = "changed"

# piped (stdout not a TTY): quiet
rc, out, err = run(sb, "list", "--project", "TT", env=ENV)
assert MARK not in err, err
# forced
rc, out, err = run(sb, "list", "--project", "TT", env={**ENV, "TIX_INBOX_NUDGE": "1"})
assert "ticket(s) changed" in err, err
rc, out, err = run(sb, "list", "--project", "TT", env={**ENV, "TIX_INBOX_NUDGE": "1"})
assert "ticket(s) changed" in err, err          # forced = every time

def on_tty(env):
    """Run `tix list` with a real pty as stdout; return stderr."""
    m, s = pty.openpty()
    p = subprocess.run([*CLI, "list", "--project", "TT"], env=environ(sb, env), cwd=sb,
                       stdout=s, stderr=subprocess.PIPE, text=True)
    os.close(s); os.close(m)
    return p.stderr

assert "ticket(s) changed" in on_tty(ENV)        # tty, first time: shown
assert MARK not in on_tty(ENV)                   # tty, same count within 5 min: quiet
run(sb, "note", "add", k, "another ping", "--author", "bob")
assert "ticket(s) changed" in on_tty(ENV)        # count changed: shown again
assert MARK not in on_tty({**ENV, "TIX_INBOX_NUDGE": "0"})
print("ti102a ok")
