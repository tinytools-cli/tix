"""TI-128: simultaneous --append-desc keeps every text; the inbox never marks unseen items read."""
from concurrent.futures import ThreadPoolExecutor
from helpers import load, make_sandbox, ok, run, seed

N = 30
sb = make_sandbox()
k = seed(sb)
ok(sb, "update", k, "--desc", "start")
with ThreadPoolExecutor(max_workers=N) as ex:
    results = list(ex.map(lambda i: run(sb, "update", k, "--append-desc", f"<part {i}>"), range(N)))
assert all(rc == 0 for rc, _, _ in results), [r for r in results if r[0]][:1]
shown = ok(sb, "show", k)
missing = [i for i in range(N) if f"<part {i}>" not in shown]
assert not missing, f"{len(missing)} of {N} appended texts lost"
assert shown.startswith("id:") and "description: start\n\n<part" in shown

# A note that lands between reading the inbox and marking it seen must still be unread afterwards.
db = load(sb, "db")
ok(sb, "inbox", "alice")
tid = db.resolve_ticket_id(k)
db.add_note(tid, "shown", author="bob")
upto = db.latest_ids()
db.add_note(tid, "before the read", author="bob")
items = db.get_inbox("alice", upto=upto)
db.add_note(tid, "after the read", author="bob")
db.mark_inbox_seen("alice", upto)
assert [i["text"] for i in items] == ["shown"], items
assert [i["text"] for i in db.get_inbox("alice")] == ["before the read", "after the read"]
db.mark_inbox_seen("alice", (0, 0))  # a slower, older reader can't move the mark back
assert [i["text"] for i in db.get_inbox("alice")] == ["before the read", "after the read"]

# Same through the CLI, with a writer running all the while: every note is shown exactly once.
ok(sb, "inbox", "alice")
with ThreadPoolExecutor(max_workers=2) as ex:
    writer = ex.submit(lambda: [db.add_note(tid, f"<n{i}>", author="bob") for i in range(120)])
    seen = ""
    while not writer.done():
        seen += ok(sb, "inbox", "alice", "--all")
    seen += ok(sb, "inbox", "alice", "--all")
counts = [seen.count(f"<n{i}>") for i in range(120)]
assert counts == [1] * 120, counts
print(f"ok: {N} concurrent appends all kept; inbox shows each note exactly once")
