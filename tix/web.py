from pathlib import Path
from typing import Optional
from urllib.parse import urlsplit

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from . import db as tixdb

tixdb.init_db()

app = FastAPI(title="tix")


def _name_port(netloc):
    """'Example.com:8791' -> ('example.com', 8791). No port, 80 and 443 are all None: a browser leaves the
    default port out. (None, None) if it isn't a plain host."""
    try:
        parts = urlsplit(f"//{netloc}")
        if not parts.hostname or parts.netloc != netloc or "@" in netloc:
            return None, None
        return parts.hostname.rstrip("."), None if parts.port in (80, 443) else parts.port
    except ValueError:
        return None, None


ALLOWED_NAMES = {_name_port(h)[0] for h in tixdb.web_hosts()} - {None}
# Not the loopback names: other local servers share those, and their pages are not tix.
OWN_ADDRESSES = {_name_port(h) for h in tixdb.web_hosts() if h not in tixdb.LOOPBACK_HOSTS}


@app.middleware("http")
async def refuse_foreign_requests(request, call_next):
    """There is no login, so the browser must not become a way in for other sites. A page on another site
    can point its own name at this machine (then Host is a foreign name) or just send a write here (then
    Origin is a foreign one). Programs other than browsers send no Origin and are unaffected."""
    host = request.headers.get("host", "")
    if _name_port(host)[0] not in ALLOWED_NAMES:
        return JSONResponse({"detail": f"tix does not answer to the host name '{host}'. If this is your own address "
                                       "for it, add the name to TIX_WEB_HOSTS where the web server starts, and "
                                       "restart it."}, status_code=403)
    origin = request.headers.get("origin")
    if origin is not None and request.method not in ("GET", "HEAD", "OPTIONS"):
        source = _name_port(origin.partition("://")[2])
        # the second test is for a proxy that replaces Host with its own idea of the name
        if source[0] is None or (source != _name_port(host) and source not in OWN_ADDRESSES):
            return JSONResponse({"detail": f"refused: this change was sent by a page from '{origin}', not by tix. "
                                           "If that is your own address for tix, add it to TIX_WEB_HOSTS (name:port) "
                                           "where the web server starts, and restart it."}, status_code=403)
    return await call_next(request)


@app.exception_handler(tixdb.TixError)
def tix_error(request, exc):
    """Any refused change is the caller's to fix: a 4xx with the reason, never a bare 500. The web
    page looks at `code` for the cases it can offer a way out of."""
    body = {"detail": str(exc)}
    if isinstance(exc, tixdb.NeedsNote):
        body["code"] = "needs_note"
    if isinstance(exc, tixdb.NeedsCriteria):
        body["code"] = "needs_criteria"
    if isinstance(exc, tixdb.Conflict):
        return JSONResponse({**body, "code": "conflict"}, status_code=409)
    return JSONResponse(body, status_code=400)


class TicketIn(BaseModel):
    type: str = "task"
    title: str
    description: str = ""
    status: str = "todo"
    priority: str = "med"
    parent_id: Optional[str] = None
    blocked_by: Optional[str] = None
    blocked_on: str = ""
    project: str  # required — every ticket needs one, see db.add_ticket
    team: str = ""
    assignee: str = ""
    model: str  # required — which model is doing the work, see db.add_ticket
    tags: str = ""
    no_note_reason: str = ""  # needed to add a ticket that is already closed
    no_criteria_reason: str = ""  # for automated creators whose description has no acceptance criteria


class TicketPatch(BaseModel):
    """Send only what changes. parent_id and blocked_by: null or "" clears; null elsewhere is ignored."""
    type: Optional[str] = None
    title: Optional[str] = None
    description: Optional[str] = None
    status: Optional[str] = None
    priority: Optional[str] = None
    parent_id: Optional[str] = None
    blocked_by: Optional[str] = None
    blocked_on: Optional[str] = None
    project: Optional[str] = None
    team: Optional[str] = None
    assignee: Optional[str] = None
    model: Optional[str] = None
    tags: Optional[str] = None
    staging_sha: Optional[str] = None
    prod_sha: Optional[str] = None
    no_note_reason: str = ""  # needed to close a ticket that has no notes
    expected_updated_at: Optional[str] = None  # the updated_at you last read: 409 if it has moved


class ProjectIn(BaseModel):
    name: str
    folder: str  # required — where this project's context/files live. Recorded, never created from here
    key: Optional[str] = None


class TeamIn(BaseModel):
    name: str


def _resolve_or_404(tid: str) -> int:
    real = tixdb.resolve_ticket_id(tid)
    if real is None:
        raise HTTPException(404, f"no such ticket '{tid}'")
    return real


@app.get("/api/tickets")
def api_list(status: Optional[str] = None, type: Optional[str] = None,
             priority: Optional[str] = None, parent_id: Optional[str] = None,
             blocked_by: Optional[str] = None, blocked_on: Optional[str] = None, project: Optional[str] = None, team: Optional[str] = None,
             assignee: Optional[str] = None, model: Optional[str] = None, q: Optional[str] = None,
             brief: bool = False):
    """brief=true leaves out the descriptions, which are most of the bytes."""
    pid = _resolve_or_404(parent_id) if parent_id else None
    bid = _resolve_or_404(blocked_by) if blocked_by else None
    rows = tixdb.list_tickets(status, type, priority, pid, project, team, assignee, model, bid, blocked_on, q)
    if brief:
        for r in rows:
            del r["description"]
    return rows


@app.post("/api/tickets")
def api_add(t: TicketIn):
    pid = _resolve_or_404(t.parent_id) if t.parent_id else None
    bid = _resolve_or_404(t.blocked_by) if t.blocked_by else None
    tid = tixdb.add_ticket(t.type, t.title, t.description, t.status, t.priority, pid,
                           t.project, t.team, t.assignee, t.model, t.tags, bid,
                           blocked_on=t.blocked_on, no_note_reason=t.no_note_reason,
                           no_criteria_reason=t.no_criteria_reason)
    return tixdb.get_ticket(tid)


@app.get("/api/tickets/{tid}")
def api_get(tid: str):
    t = tixdb.get_ticket(_resolve_or_404(tid))
    return t


@app.patch("/api/tickets/{tid}")
def api_patch(tid: str, patch: TicketPatch):
    real_id = _resolve_or_404(tid)
    clearable = ("parent_id", "blocked_by")
    fields = {k: v for k, v in patch.model_dump(exclude_unset=True).items()
              if (v is not None or k in clearable) and k not in ("no_note_reason", "expected_updated_at")}
    if not fields:
        raise HTTPException(400, "no fields to update")
    for link in clearable:
        if link in fields:
            fields[link] = _resolve_or_404(fields[link]) if fields[link] else None
    return tixdb.update_ticket(real_id, no_note_reason=patch.no_note_reason,
                               expected_updated_at=patch.expected_updated_at, **fields)


@app.delete("/api/tickets/{tid}")
def api_delete(tid: str):
    real_id = _resolve_or_404(tid)
    try:
        tixdb.delete_ticket(real_id, by="web")
    except tixdb.TixError as e:
        raise HTTPException(409, str(e))
    return {"ok": True}


class NoteIn(BaseModel):
    text: str
    author: str = ""


@app.get("/api/tickets/{tid}/notes")
def api_notes_list(tid: str):
    return tixdb.list_notes(_resolve_or_404(tid))


@app.post("/api/tickets/{tid}/notes")
def api_notes_add(tid: str, n: NoteIn):
    if not n.author.strip():
        raise HTTPException(400, "author is required -- a note with no author is unreadable history")
    real_id = _resolve_or_404(tid)
    tixdb.add_note(real_id, n.text, n.author)
    return tixdb.list_notes(real_id)


@app.get("/api/activity")
def api_activity(limit: int = 20, project: Optional[str] = None, team: Optional[str] = None,
                  status: Optional[str] = None, type: Optional[str] = None,
                  priority: Optional[str] = None, assignee: Optional[str] = None,
                  model: Optional[str] = None):
    return tixdb.recent_activity(limit, project, team, status, type, priority, assignee, model)


@app.get("/api/projects")
def api_projects():
    return tixdb.list_projects_registry()


@app.post("/api/projects")
def api_project_add(p: ProjectIn):
    try:
        return tixdb.add_project(p.name, p.folder, p.key, create=False)
    except tixdb.TixError as e:
        raise HTTPException(400, str(e))


class ProjectRename(BaseModel):
    name: str


@app.patch("/api/projects/{identifier}")
def api_project_rename(identifier: str, p: ProjectRename):
    try:
        return tixdb.rename_project(identifier, p.name)
    except tixdb.TixError as e:
        raise HTTPException(400, str(e))


@app.get("/api/teams")
def api_teams():
    return tixdb.list_teams_registry()


@app.post("/api/teams")
def api_team_add(t: TeamIn):
    return tixdb.add_team(t.name)


@app.get("/api/stats")
def api_stats():
    return tixdb.dashboard_stats()


@app.get("/api/meta")
def api_meta():
    return {
        "types": tixdb.TYPES,
        "statuses": tixdb.STATUSES,
        "priorities": tixdb.PRIORITIES,
        "projects": [p["name"] for p in tixdb.list_projects_registry()],
        "teams": [t["name"] for t in tixdb.list_teams_registry()],
    }


static_dir = Path(__file__).parent / "static"
app.mount("/static", StaticFiles(directory=static_dir), name="static")


@app.get("/")
def index():
    return FileResponse(static_dir / "index.html")


def main():
    """Entry point for the `tix-web` console script -- `uvicorn web:app` works too,
    this just saves remembering the module:app spelling."""
    import os
    import uvicorn
    uvicorn.run(app, host="127.0.0.1", port=int(os.environ.get("TIX_WEB_PORT", "8791")))
