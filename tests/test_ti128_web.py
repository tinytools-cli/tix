"""TI-128: the web API follows the same rules as the CLI, clears links, refuses stale saves, and
combines search with the other filters. Plus checks on the page itself that need no browser."""
import re
from helpers import CRITERIA, CODE, Server, add, field, make_sandbox, ok, seed

sb = make_sandbox()
epic = seed(sb)
child = add(sb, "child apple", "--parent", epic, "--assignee", "bob")
other = add(sb, "other apple", "--assignee", "carol", "--desc", "long text\n\n" + CRITERIA)
ok(sb, "team", "add", "Red")

with Server(sb) as web:
    def patch(key, want, **body):
        code, answer = web.request("PATCH", f"/api/tickets/{key}", body)
        assert code == want, (key, body, code, answer)
        return answer

    # 2.2 / 2.3 / 2.4
    assert "loop" in patch(epic, 400, parent_id=child)["detail"]
    assert "own parent" in patch(epic, 400, parent_id=epic)["detail"]
    assert patch(child, 200, parent_id=None)["parent_id"] is None
    patch(child, 200, parent_id=epic, blocked_by=other)
    t = patch(child, 200, parent_id="", blocked_by=None)
    assert t["parent_id"] is None and t["blocked_by"] is None
    assert patch(child, 200, title=None, priority="high")["title"] == "child apple"  # null elsewhere: ignored
    for method in ("GET", "PATCH", "DELETE"):
        assert web.request(method, "/api/tickets/99999", {"title": "x"} if method == "PATCH" else None)[0] == 404, method

    # 2.6
    new = {"title": "x", "project": "TT", "model": "haiku", "description": CRITERIA}
    assert web.request("POST", "/api/tickets", {**new, "status": "blocked"})[0] == 400
    code, answer = web.request("POST", "/api/tickets", {**new, "status": "done"})
    assert code == 400 and answer["code"] == "needs_note", answer
    assert patch(child, 400, status="done")["code"] == "needs_note"
    assert field(sb, child, "status") == "todo"
    patch(child, 200, status="blocked", blocked_on="carol")
    patch(child, 400, blocked_on="")
    patch(child, 200, blocked_on="", status="todo")
    patch(child, 200, status="done", no_note_reason="duplicate")
    assert "closed without note: duplicate" in ok(sb, "note", "list", child)

    # 3.2: a save based on an old copy is refused, even within the same second; nothing is written
    opened = web.request("GET", f"/api/tickets/{other}")[1]
    ok(sb, "update", other, "--append-desc", "from an agent")
    answer = patch(other, 409, title="mine", expected_updated_at=opened["updated_at"])
    assert answer["code"] == "conflict", answer
    assert field(sb, other, "title") == "other apple"
    stamp = web.request("GET", f"/api/tickets/{other}")[1]["updated_at"]
    for i in range(5):
        after = patch(other, 200, title=f"mine {i}", expected_updated_at=stamp)["updated_at"]
        assert after != stamp
        patch(other, 409, title="stale", expected_updated_at=stamp)
        stamp = after
    assert "from an agent" in ok(sb, "show", other)
    ok(sb, "note", "add", other, "a note also counts")
    patch(other, 409, title="stale", expected_updated_at=stamp)

    # 6.2 / 6.4 / 6.6
    def keys(query):
        return [t["ticket_key"] for t in web.request("GET", f"/api/tickets?{query}")[1]]
    ok(sb, "update", other, "--title", "other apple", "--team", "Red")
    assert sorted(keys("q=apple")) == sorted([child, other])
    assert keys("q=apple&assignee=carol") == [other]
    assert keys("q=apple&status=done") == [child]
    assert keys("q=apple&team=Red&priority=urgent") == []
    assert patch(other, 200, team="")["team"] == ""
    code, brief = web.request("GET", "/api/tickets?brief=true")
    assert all("description" not in t for t in brief) and len(brief) == 3
    assert "description" in web.request("GET", "/api/tickets")[1][0]

# The page: every filter is wired, every id the script asks for exists.
page = (CODE / "static" / "index.html").read_text()
for f in re.findall(r'<select id="(f-\w+)"', page):
    assert f"getElementById('{f}').addEventListener('change'" in page, f"{f} does nothing when changed"
ids = set(re.findall(r'\bid="([\w-]+)"', page))
assert set(re.findall(r"getElementById\('([\w-]+)'\)", page)) <= ids
print("ok: web API rules, clearing, stale saves, filters")
