"""TI-133: a new ticket without acceptance criteria is refused (CLI and web) and nothing is created;
--no-criteria-reason is the logged way out; editing tickets never asks."""
from helpers import Server, make_sandbox, ok, run, seed

sb = make_sandbox()
seed(sb)


def add(*a):
    return run(sb, "add", "t", "--project", "TT", "--model", "haiku", *a)


def count():
    return len(ok(sb, "list", "--all").splitlines())


TEMPLATE = ("## Acceptance Criteria\n(Concrete and testable -- someone else should be able to check.)\n"
            "- Given [context], when [action], then [outcome]\n")
BAD = ["", "no criteria", "we are not done whenever", "x; done when: inline", "## Acceptance Criteria",
       "## Acceptance Criteria\n\n- \n- [ ]\n1. ", TEMPLATE, "## Acceptance Criteria\n## Notes\ntext",
       "x\\n\\n## Acceptance Criteria\\n- literal backslashes", "Done when:", "### Acceptance Criteria\n- x"]
GOOD = ["x\n\n## Acceptance Criteria\n- works", "## acceptance criteria\n### web\n- works", "x\n\nDone when: it works",
        "x\n- done-when: it works", "**Done when** it works", "Done when:\n- it works", TEMPLATE + "- login works\n"]

before = count()
for type_ in ("epic", "story", "task", "bug", "support"):
    rc, out, err = add("--type", type_)
    assert rc != 0 and "created TT" not in out, (type_, rc, out, err)
    for s in ("## Acceptance Criteria", "Done when", "--no-criteria-reason", "not created"):
        assert s in err, (s, err)
for desc in BAD:
    rc, out, err = add("--desc", desc)
    assert rc != 0, (desc, out, err)
assert add("--no-criteria-reason", "  ")[0] != 0
assert run(sb, "add", "t", "--project", "TT", "--model", "haiku", "--desc", "-", stdin="nothing")[0] != 0
assert count() == before
# a refusal doesn't use up a ticket number
assert ok(sb, "add", "next", "--project", "TT", "--model", "haiku", "--desc", GOOD[0]).split()[1] == "TT-2"
for desc in GOOD:
    rc, out, err = add("--desc", desc)
    assert rc == 0, (desc, err)

# the way out is logged, and does not stand in for the closing note
key = ok(sb, "add", "auto", "--project", "TT", "--model", "haiku", "--no-criteria-reason", "made by a script").split()[1]
assert "created without acceptance criteria: made by a script" in ok(sb, "note", "list", key)
rc, out, err = run(sb, "update", key, "--status", "done")
assert rc != 0 and "no note" in err, (rc, err)
# editing a ticket without criteria keeps working
ok(sb, "update", key, "--title", "renamed", "--desc", "still none", "--status", "in_progress")
ok(sb, "update", key, "--append-desc", "more")
ok(sb, "note", "add", key, "did it")
ok(sb, "update", key, "--status", "done")

with Server(sb) as web:
    new = {"title": "w", "project": "TT", "model": "haiku"}
    before = count()
    for extra in ({}, {"description": "none"}, {"description": TEMPLATE}, {"status": "done"}, {"no_criteria_reason": " "}):
        code, answer = web.request("POST", "/api/tickets", {**new, **extra})
        assert code == 400 and answer["code"] == "needs_criteria", (extra, code, answer)
        assert "## Acceptance Criteria" in answer["detail"]
    assert count() == before
    assert web.request("POST", "/api/tickets", {**new, "description": GOOD[0]})[0] == 200
    code, t = web.request("POST", "/api/tickets", {**new, "no_criteria_reason": "imported"})
    assert code == 200, t
    assert "imported" in web.request("GET", f"/api/tickets/{t['ticket_key']}/notes")[1][0]["text"]
    assert web.request("PATCH", f"/api/tickets/{t['ticket_key']}", {"description": "edited", "title": "e"})[0] == 200
print("ok: tickets without acceptance criteria are refused at creation only")
