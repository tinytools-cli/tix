"""TI-131: `tix guard check` counts tool calls that really ran, not text that mentions them; it stays
inside its checkpoint folder; and it lets the turn end when it can't read the transcript."""
import json
import os
import subprocess
from helpers import ROOT, make_sandbox, ok, run, seed

sb = make_sandbox()
key = seed(sb)
count = 0


def call(name, args, output="", error=False, result=True):
    """A tool call and its result, as Claude Code records them."""
    global count
    count += 1
    use = {"type": "assistant", "message": {"role": "assistant", "content": [
        {"type": "tool_use", "id": f"t{count}", "name": name, "input": args}]}}
    answer = {"type": "user", "message": {"role": "user", "content": [
        {"tool_use_id": f"t{count}", "type": "tool_result", "content": output, "is_error": error}]}}
    return [use, answer] if result else [use]


def bash(command, output="", error=False, **extra):
    return call("Bash", {"command": command, **extra}, output, error)


def text(words, kind="assistant"):
    return [{"type": kind, "message": {"role": kind, "content": [{"type": "text", "text": words}]}}]


def lines(entries):
    return "".join(e if isinstance(e, str) else json.dumps(e, separators=(",", ":")) + "\n" for e in entries)


def check(entries, *extra):
    path = sb / "transcript.jsonl"
    path.write_text(lines(entries))
    return json.loads(ok(sb, "guard", "check", "--transcript", str(path), *extra))["decision"]


def expect(decision, *cases):
    for c in cases:
        assert check(c) == decision, (decision, c)


edit = call("Edit", {"file_path": "/x", "old_string": "a", "new_string": "b"})
commit = bash("git commit -m x", "[main 1] x")

# Work
expect("block", edit, commit,
       call("Write", {"file_path": "/x", "content": "c"}),
       call("MultiEdit", {"file_path": "/x", "edits": []}),
       call("NotebookEdit", {"notebook_path": "/x", "new_source": "c"}),
       bash("git -C /some/dir commit -m x"), bash("git -C '/a dir' -c user.name='A B' --no-pager push"),
       bash("cd /x && git add -A && git commit -m \"$(cat <<'EOF'\nmessage\nEOF\n)\""),
       bash("sudo -u bob systemctl restart web"), bash("ls\nrm -rf build"), bash("A=1 timeout 5 rm x"),
       bash("for f in a b; do rm $f; done"), bash("bash -c 'cd /x; git push'"), bash("ssh -p 22 host 'rm x'"),
       bash("ssh host bash <<'EOF'\nrm x\nEOF"), bash("ls | xargs -n 1 rm"), bash("x=$(git push 2>&1)"),
       bash("git commit -m x && false", "Exit code 1", error=True))

# Not work: prose, quoted text, reading, a call that failed or never ran
expect("allow",
       text("I will not rm anything, nor git commit it."), text("please git push and rm x", "user"),
       [{"type": "user", "message": {"role": "user", "content": "git commit it"}}],
       [{"type": "other-record", "message": edit[0]["message"]}],
       bash("echo 'then git commit it'"), bash("grep -rn \"git push\" ."), bash("ls # then rm x"),
       bash("cat <<'EOF'\ngit commit\nrm x\nEOF"), bash("git -C /x status"), bash("git log --grep commit"),
       bash("cat notes", "run git commit, then rm x"),
       call("Read", {"file_path": "/x"}, '{"name":"Edit"}'), call("Agent", {"prompt": "git commit and rm x"}),
       call("Edit", {"file_path": "/x"}, "no match", error=True), bash("git commit -m x", "Exit code 1", error=True),
       call("Edit", {"file_path": "/x"}, result=False))

# tix calls that count
for command, output in (
        ("tix add 'x' --project TT --model haiku", "warning: no criteria\ncreated TT-2"),
        ("tix update TT-1 --status done", "updated TT-1"),
        ("cd /x && tix note add TT-1 - <<'EOF'\nrm x\nEOF", "note added"),
        ("/usr/local/bin/tix note add TT-1 hi --decision --by a", "decision added"),
        ("tix add x > /dev/null", ""), ('K="$(tix add x)"', ""), ("K=$(tix add x | awk '{print $2}'); echo $K", "TT-2"),
        ("echo \"new: $(tix add x)\"", "new: created TT-2"), ("bash <<'EOF'\ntix add x\nEOF", "created TT-2")):
    expect("allow", commit + bash(command, output))
expect("allow", commit + bash("tix add x; false", "created TT-2", error=True),
       commit + bash("tix add x", "running", run_in_background=True),
       commit + call("Bash", {"command": "tix add x"}, result=False),
       commit + bash("tix add x", [{"type": "text", "text": "created TT-2"}]))

# and those that don't: mentioned, failed, or only reading
expect("block",
       commit + call("Read", {"file_path": "/CLAUDE.md"}, 'tix add "title"\ncreated TT-2'),
       commit + text('I ran tix add "x"'), commit + bash("grep 'tix add' README.md", "tix add x"),
       commit + bash("echo tix add x"), commit + bash("cat <<EOF\ntix add x\nEOF"),
       commit + bash("tix add x", "Error: Missing option '--model'.", error=True),
       commit + bash("tix add x 2>&1 | tail -3", "Error: Missing option '--model'."),
       commit + bash("tix add x || true", "no such project"), commit + bash("tix add 'a > b' | tail -1", "no such project"),
       commit + bash("tix list", "TT-1"), commit + bash("tix note list TT-1", "no notes"))
# the real program's own output
out = ok(sb, "note", "add", key, "text") + ok(sb, "update", key, "--priority", "high")
assert out.split("\n")[:2] == ["note added", f"updated {key}"], out

# role-confs still extend, or replace, the built-in patterns
conf = sb / "role.conf"
conf.write_text('# comment\nsend-mail\\s+--now\n"name":"mcp__mail__send"\nGMAIL_SEND\n')
for work in (bash("send-mail --now bob"), call("mcp__mail__send", {"to": "bob"}),
             call("mcp__tools__run", {"slug": "GMAIL_SEND"})):
    assert check(work) == "allow" and check(work, "--conf", str(conf)) == "block", work
    assert check(work, "--conf", str(conf), "--conf-only") == "block"
assert check(edit, "--conf", str(conf)) == "block"
assert check(edit, "--conf", str(conf), "--conf-only") == "allow"
assert check(call("SendMessage", {"message": "send-mail --now"}), "--conf", str(conf)) == "allow"

# Unreadable input: never a block, never an error
expect("allow", edit + ["{broken\n"], edit + ["[1]\n"], ["\n"], [], edit + ['{"type":"assistant","message":5}\n'],
       [{"type": "assistant", "message": {"content": [{"type": "tool_use"}, 3]}}] + edit,
       call("Bash", {}), call("Bash", {"command": None}), call("Bash", None), call("Edit", 5, None),
       bash("echo 'unbalanced $( ` \""), bash("<<"), bash(")))((("), bash("bash -c " * 50 + "x"))
assert json.loads(ok(sb, "guard", "check", "--transcript", "/nonexistent"))["decision"] == "allow"
(sb / "transcript.jsonl").write_bytes(b"\xff\xfe\x00junk")
assert json.loads(ok(sb, "guard", "check", "--transcript", str(sb / "transcript.jsonl")))["decision"] == "allow"

# The checkpoint: reviewed work is not flagged again, and a line still being written is not lost
session = ("--session", "11111111-2222-3333-4444-555555555555")
done = edit + bash("tix update TT-1", "updated TT-1")
assert check(done, *session) == "allow"
assert (sb / "home/.tix/guard-checkpoints" / f"{session[1]}.offset").read_text() == str(len(lines(done)))
assert check(done + text("bye"), *session) == "allow"
half = lines(commit)
assert check(done + [half[:20]], *session) == "allow"
assert check(done + [half], *session) == "block"

# A session id can't lead out of the checkpoint folder
before = {p for p in sb.rglob("*") if "guard-checkpoints" not in str(p)}
for bad in ("../../escaped", "/tmp/tix-escaped", "..", "a/b", "x" * 500, "é\n"):
    assert check(done, "--session", bad) == "allow"
assert {p for p in sb.rglob("*") if "guard-checkpoints" not in str(p)} == before
assert not os.path.exists("/tmp/tix-escaped.offset")
names = [p.name for p in (sb / "home/.tix/guard-checkpoints").iterdir()]
assert len(names) == 7 and all(len(n) < 130 for n in names), names

# --format lines
for line, decision in (("git -C /x commit -m y", "block"), ("git -C /x status", "allow"), ("tix add x\ngit push", "allow")):
    assert json.loads(ok(sb, "guard", "check", "--format", "lines", stdin=line))["decision"] == decision, line

# Through the shipped Claude Code hook
(sb / "bin").mkdir()
wrapper = sb / "bin" / "tix"
from helpers import CLI, environ
wrapper.write_text("#!/bin/sh\nexec " + " ".join(CLI) + ' "$@"\n')
wrapper.chmod(0o755)
(sb / "transcript.jsonl").write_text(lines(edit))
for active, blocked in ((False, True), (True, False)):
    p = subprocess.run(["bash", str(ROOT / "adapters" / "claude-code-stop-hook.sh")], cwd=sb, text=True, capture_output=True,
                       env={**environ(sb), "PATH": f"{sb / 'bin'}:{os.environ['PATH']}"},
                       input=json.dumps({"transcript_path": str(sb / "transcript.jsonl"), "session_id": "s", "stop_hook_active": active}))
    assert p.returncode == 0 and ('"block"' in p.stdout) == blocked, (active, p)
print("ok: guard counts real tool calls, fails open, stays in its folder")
