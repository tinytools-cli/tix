import hashlib
import heapq
import json
import os
import re
import shutil
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path

# Resolution order: $TIX_DB_PATH override, else a per-user data dir (~/.tix/tix.db) so a
# pip-installed copy doesn't try to write into site-packages. Running the repo in place
# (dev mode) works the same way -- set TIX_DB_PATH if you want it colocated with the code.
_default_dir = Path.home() / ".tix"
_default_dir.mkdir(parents=True, exist_ok=True)
DB_PATH = Path(os.environ.get("TIX_DB_PATH") or (_default_dir / "tix.db"))

# Names the web page answers to. A request under any other name is refused, because that is how a
# hostile web page reaches a server on this machine (DNS rebinding). $TIX_WEB_HOSTS adds more, comma or
# space separated: name, or name:port when browsers see a port other than 80/443 at a proxy.
LOOPBACK_HOSTS = ("localhost", "127.0.0.1", "[::1]")
# This installation's own address(es), same format.
EXTRA_HOSTS = ()


def web_hosts():
    """Every allowed name. A pasted address (https://name/) counts as the name in it."""
    added = re.findall(r"[^,\s]+", os.environ.get("TIX_WEB_HOSTS", ""))
    return [*LOOPBACK_HOSTS, *EXTRA_HOSTS, *(re.sub(r"^https?://|/+$", "", h) for h in added)]


TYPES = ("epic", "story", "task", "bug", "support")
# Release stages (TI-98): in_progress -> on_staging (built, live on staging) -> in_prod (live in
# production). `done` stays the general "finished" state for work that doesn't ship.
STATUSES = ("todo", "in_progress", "blocked", "on_staging", "in_prod", "done")
# Statuses that are no longer "open work": `list --open`, the web "unresolved" filter and the
# dashboard open counts exclude these. on_staging IS still open -- it is waiting for prod.
CLOSED_STATUSES = ("in_prod", "done")
PRIORITIES = ("low", "med", "high", "urgent")
# ORDER BY term: most important first (sorting the text itself would put "high" last).
PRIORITY_ORDER = "CASE t.priority WHEN 'urgent' THEN 0 WHEN 'high' THEN 1 WHEN 'med' THEN 2 ELSE 3 END"
# Seeded into the teams table on first migration — a starting point, not a hard limit.
DEFAULT_TEAMS = ("Engineering", "Sales", "Marketing", "Support", "Ops")

SCHEMA = """
CREATE TABLE IF NOT EXISTS tickets (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ticket_key TEXT,
    type TEXT NOT NULL CHECK(type IN ('epic','story','task','bug','support')),
    title TEXT NOT NULL,
    description TEXT DEFAULT '',
    status TEXT NOT NULL DEFAULT 'todo' CHECK(status IN ('todo','in_progress','blocked','on_staging','in_prod','done')),
    priority TEXT NOT NULL DEFAULT 'med' CHECK(priority IN ('low','med','high','urgent')),
    parent_id INTEGER REFERENCES tickets(id),
    blocked_by INTEGER REFERENCES tickets(id),
    blocked_on TEXT DEFAULT '',
    project TEXT DEFAULT '',
    team TEXT DEFAULT '',
    assignee TEXT DEFAULT '',
    model TEXT DEFAULT '',
    tags TEXT DEFAULT '',
    staging_sha TEXT DEFAULT '',
    prod_sha TEXT DEFAULT '',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_tickets_status ON tickets(status);
CREATE INDEX IF NOT EXISTS idx_tickets_type ON tickets(type);
CREATE INDEX IF NOT EXISTS idx_tickets_parent ON tickets(parent_id);
CREATE TABLE IF NOT EXISTS projects (
    key TEXT PRIMARY KEY,
    name TEXT NOT NULL UNIQUE COLLATE NOCASE,
    next_seq INTEGER NOT NULL DEFAULT 1,
    folder TEXT DEFAULT '',
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS teams (
    name TEXT PRIMARY KEY COLLATE NOCASE,
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS notes (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ticket_id INTEGER NOT NULL REFERENCES tickets(id) ON DELETE CASCADE,
    author TEXT DEFAULT '',
    text TEXT NOT NULL,
    created_at TEXT NOT NULL,
    kind TEXT NOT NULL DEFAULT 'note',
    decided_by TEXT DEFAULT '',
    channel TEXT DEFAULT ''
);
CREATE INDEX IF NOT EXISTS idx_notes_ticket ON notes(ticket_id);
CREATE TABLE IF NOT EXISTS ticket_events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ticket_id INTEGER NOT NULL REFERENCES tickets(id) ON DELETE CASCADE,
    field TEXT NOT NULL,
    old_value TEXT,
    new_value TEXT,
    author TEXT DEFAULT '',
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_ticket_events_ticket ON ticket_events(ticket_id);
CREATE TABLE IF NOT EXISTS inbox_watermarks (
    assignee TEXT PRIMARY KEY COLLATE NOCASE,
    last_event_id INTEGER NOT NULL DEFAULT 0,
    last_note_id INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS watches (
    watcher TEXT NOT NULL COLLATE NOCASE,
    ticket_id INTEGER NOT NULL REFERENCES tickets(id) ON DELETE CASCADE,
    PRIMARY KEY (watcher, ticket_id)
);
CREATE TABLE IF NOT EXISTS deleted_tickets (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ticket_id INTEGER NOT NULL,
    ticket_key TEXT,
    title TEXT NOT NULL,
    deleted_by TEXT NOT NULL,
    deleted_at TEXT NOT NULL,
    record TEXT NOT NULL
);
"""


class TixError(ValueError):
    """Raised for user-facing validation failures (unregistered project/team, etc)."""


class NeedsNote(TixError):
    """Refused: this would close a ticket that has no notes and no reason for that."""


class NeedsBlockedOn(TixError):
    """Refused: this would leave a ticket blocked without saying on whom or what."""


class NeedsCriteria(TixError):
    """Refused: a new ticket does not say how someone can check it is done."""


class Conflict(TixError):
    """Refused: the ticket changed since the caller read it."""


def now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def now_exact():
    """For tickets.updated_at: fine enough that two edits in one second still differ, so a stale
    save can be told from a current one."""
    return datetime.now(timezone.utc).isoformat(timespec="microseconds")


def norm_assignee(name):
    """Assignees are stored lowercase + trimmed and matched case-insensitively, so
    'Alice' and 'alice' are one person (TI-76)."""
    return (name or "").strip().lower()


def norm_blocked_on(value):
    """TI-101: who/what a ticket waits on. A ticket key (NS-3) is stored UPPERCASE; anything
    else is a person, stored lowercase like assignees. '' clears. Separate from blocked_by
    (the ticket FK)."""
    v = (value or "").strip()
    if re.fullmatch(r"[A-Za-z][A-Za-z0-9]*-\d+", v):
        return v.upper()
    return v.lower()


def norm_sha(value, label="sha"):
    """Commit ids are stored lowercase; 7-40 hex chars (abbreviated or full). '' clears."""
    v = (value or "").strip().lower()
    if v and not re.fullmatch(r"[0-9a-f]{7,40}", v):
        raise TixError(f"{label} must be a git commit id (7-40 hex characters), got '{value}'")
    return v


def get_conn():
    # TI-115: wait up to 30 s for a competing writer instead of failing fast.
    conn = sqlite3.connect(DB_PATH, timeout=30)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA busy_timeout = 30000")
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def get_conn_ro():
    """Read-only connection (SQLite mode=ro): cannot write, cannot start a write transaction."""
    conn = sqlite3.connect(f"file:{DB_PATH}?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    return conn


@contextmanager
def session(write=False, readonly=False):
    """The one way to use the database: commits on success, and on ANY failure rolls back and
    closes. A connection left open mid-write keeps the write lock and blocks every other writer
    for as long as the process lives (the web server, for example).

    write=True takes the write lock up front, so values read inside (next ticket number, taken
    project keys) can't change before they are used. Constraint violations become TixError."""
    conn = get_conn_ro() if readonly else get_conn()
    try:
        if write:
            conn.execute("BEGIN IMMEDIATE")
        yield conn
        conn.commit()
    except sqlite3.IntegrityError as e:
        conn.rollback()
        if "FOREIGN KEY" in str(e):
            raise TixError("the parent or blocked-by ticket doesn't exist") from e
        raise TixError(f"the database rejected this change: {e}") from e
    except BaseException:
        conn.rollback()
        raise
    finally:
        conn.close()


def _check_choices(fields):
    """Reject an unknown type/status/priority with a message that lists the valid ones."""
    for name, allowed in (("type", TYPES), ("status", STATUSES), ("priority", PRIORITIES)):
        if name in fields and fields[name] not in allowed:
            raise TixError(f"invalid {name} '{fields[name]}' (choose from {', '.join(allowed)})")


def _outdated_tables(conn):
    """Definitions of the existing tables that predate the current SCHEMA; [] = nothing to upgrade."""
    old = {r["name"]: r["sql"] for r in conn.execute("SELECT name, sql FROM sqlite_master WHERE type='table'")}
    want = sqlite3.connect(":memory:")
    try:
        want.executescript(SCHEMA)
        names = [r[0] for r in want.execute("SELECT name FROM sqlite_master WHERE type='table'") if r[0] in old]

        def columns(c, table):
            return {r[1] for r in c.execute(f"PRAGMA table_info({table})")}
        return [old[t] for t in names if not columns(want, t) <= columns(conn, t)
                or (t == "tickets" and "on_staging" not in old[t])]
    finally:
        want.close()


def _backup_before_migration(conn, outdated):
    """Copy the database next to itself before its tables are changed. Returns the copy's path.

    The name carries the date and a fingerprint of the outdated tables, and an existing copy is kept: a
    migration that keeps failing, or several commands starting at once, make one copy, not one each."""
    fingerprint = hashlib.sha256("\n".join(outdated).encode()).hexdigest()[:8]
    target = Path(f"{DB_PATH}.pre-migration-{datetime.now(timezone.utc):%Y%m%d}-{fingerprint}")
    if target.exists():
        return target
    partial = Path(f"{target}.{os.getpid()}.partial")
    try:
        os.close(os.open(partial, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600))
        copy = sqlite3.connect(partial)
        try:
            conn.backup(copy)
        finally:
            copy.close()
        shutil.copymode(DB_PATH, partial)
        try:
            os.link(partial, target)  # unlike a rename, never replaces a copy someone else just made
        except FileExistsError:
            pass
        except OSError:  # no hard links on this filesystem
            os.replace(partial, target)
    except (OSError, sqlite3.Error) as e:
        raise TixError(f"this database needs an upgrade, but the backup before it failed ({e}). "
                       f"Nothing was changed. Free some space or fix permissions next to {DB_PATH}, then retry.") from e
    finally:
        partial.unlink(missing_ok=True)
    return target


def _migrate_release_stages(conn):
    """TI-98: widen the status CHECK to allow on_staging/in_prod and add staging_sha/prod_sha.
    SQLite can't ALTER a CHECK, so rebuild tickets (this covers every older layout too): new table
    from the current SCHEMA, copy every column both have, swap, recreate indexes. Idempotent --
    skipped once the stored table definition already mentions on_staging. Runs in one
    transaction (BEGIN IMMEDIATE) so a crash leaves the old table intact."""
    sql = conn.execute("SELECT sql FROM sqlite_master WHERE type='table' AND name='tickets'").fetchone()
    if not sql or "on_staging" in sql["sql"]:
        return
    conn.commit()
    conn.execute("PRAGMA foreign_keys = OFF")
    try:
        conn.execute("BEGIN IMMEDIATE")
        create_new = SCHEMA.split(";")[0].replace("CREATE TABLE IF NOT EXISTS tickets", "CREATE TABLE tickets_new")
        conn.execute("DROP TABLE IF EXISTS tickets_new")
        conn.execute(create_new)
        old_cols = [row["name"] for row in conn.execute("PRAGMA table_info(tickets)")]
        new_cols = {row["name"] for row in conn.execute("PRAGMA table_info(tickets_new)")}
        common = ", ".join(c for c in old_cols if c in new_cols)
        conn.execute(f"INSERT INTO tickets_new ({common}) SELECT {common} FROM tickets")
        conn.execute("DROP TABLE tickets")
        conn.execute("ALTER TABLE tickets_new RENAME TO tickets")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_tickets_status ON tickets(status)")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_tickets_type ON tickets(type)")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_tickets_parent ON tickets(parent_id)")
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.execute("PRAGMA foreign_keys = ON")


def _derive_key(name, taken):
    base = "".join(ch for ch in name.upper() if ch.isalnum())
    candidates = []
    if len(base) >= 2:
        candidates.append(base[:2])
    for i in range(2, len(base)):
        candidates.append(base[0] + base[i])
    i = 1
    while i <= 50:
        candidates.append(f"{base[:1] or 'X'}{i}")
        i += 1
    for c in candidates:
        if c and c not in taken:
            return c
    raise TixError(f"could not derive a project key for '{name}'")


def _backfill_needed(conn):
    """TI-115: read-only check -- True if _backfill_registries_and_keys would write anything."""
    for team in DEFAULT_TEAMS:
        if not conn.execute("SELECT 1 FROM teams WHERE name = ?", (team,)).fetchone():
            return True
    q = ("SELECT 1 FROM tickets t WHERE t.project != '' AND NOT EXISTS "
         "(SELECT 1 FROM projects p WHERE p.name = t.project COLLATE NOCASE) LIMIT 1")
    if conn.execute(q).fetchone():
        return True
    if conn.execute("SELECT 1 FROM tickets t WHERE t.team != '' AND NOT EXISTS "
                    "(SELECT 1 FROM teams x WHERE x.name = t.team) LIMIT 1").fetchone():
        return True
    return bool(conn.execute("SELECT 1 FROM tickets WHERE project != '' AND "
                             "(ticket_key IS NULL OR ticket_key = '') LIMIT 1").fetchone())


def _backfill_registries_and_keys(conn):
    """Idempotent: registers any project/team names already sitting in tickets
    (from before the registry existed) and assigns ticket_key to any ticket that
    has a project but no key yet, in id order."""
    for team in DEFAULT_TEAMS:
        conn.execute("INSERT OR IGNORE INTO teams (name, created_at) VALUES (?, ?)", (team, now()))

    project_names = [r["project"] for r in conn.execute(
        "SELECT DISTINCT project FROM tickets WHERE project != '' ORDER BY id")]
    for name in project_names:
        exists = conn.execute("SELECT 1 FROM projects WHERE name = ? COLLATE NOCASE", (name,)).fetchone()
        if not exists:
            taken = {r["key"] for r in conn.execute("SELECT key FROM projects")}
            key = _derive_key(name, taken)
            conn.execute("INSERT INTO projects (key, name, next_seq, created_at) VALUES (?, ?, 1, ?)",
                         (key, name, now()))

    team_names = [r["team"] for r in conn.execute("SELECT DISTINCT team FROM tickets WHERE team != ''")]
    for name in team_names:
        conn.execute("INSERT OR IGNORE INTO teams (name, created_at) VALUES (?, ?)", (name, now()))

    unkeyed = conn.execute(
        "SELECT id, project FROM tickets WHERE project != '' AND (ticket_key IS NULL OR ticket_key = '') ORDER BY id"
    ).fetchall()
    for row in unkeyed:
        proj = conn.execute("SELECT key, next_seq FROM projects WHERE name = ? COLLATE NOCASE", (row["project"],)).fetchone()
        if not proj:
            continue
        tkey = f"{proj['key']}-{proj['next_seq']}"
        conn.execute("UPDATE tickets SET ticket_key = ? WHERE id = ?", (tkey, row["id"]))
        conn.execute("UPDATE projects SET next_seq = next_seq + 1 WHERE key = ?", (proj["key"],))


def init_db():
    with session() as conn:
        outdated = _outdated_tables(conn)
        if outdated:
            _backup_before_migration(conn, outdated)
        conn.executescript(SCHEMA)
        _migrate_release_stages(conn)
        # TI-101: blocked_on (person or ticket key). Checked AFTER the rebuild migration above so
        # it survives it (SCHEMA also carries it for fresh/rebuilt tables); idempotent.
        cols = {row["name"] for row in conn.execute("PRAGMA table_info(tickets)")}
        if "blocked_on" not in cols:
            conn.execute("ALTER TABLE tickets ADD COLUMN blocked_on TEXT DEFAULT ''")
        # TI-100: decision notes. Plain ADD COLUMN (existing rows get kind='note'); idempotent.
        note_cols = {row["name"] for row in conn.execute("PRAGMA table_info(notes)")}
        if "kind" not in note_cols:
            conn.execute("ALTER TABLE notes ADD COLUMN kind TEXT NOT NULL DEFAULT 'note'")
        if "decided_by" not in note_cols:
            conn.execute("ALTER TABLE notes ADD COLUMN decided_by TEXT DEFAULT ''")
        if "channel" not in note_cols:
            conn.execute("ALTER TABLE notes ADD COLUMN channel TEXT DEFAULT ''")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_notes_kind ON notes(kind)")
        proj_cols = {row["name"] for row in conn.execute("PRAGMA table_info(projects)")}
        if "folder" not in proj_cols:
            conn.execute("ALTER TABLE projects ADD COLUMN folder TEXT DEFAULT ''")
        watermark_cols = {row["name"] for row in conn.execute("PRAGMA table_info(inbox_watermarks)")}
        if watermark_cols and "last_event_id" not in watermark_cols:
            # pre-release schema (timestamp-based, had a same-second tie bug) — watermarks are
            # disposable, so just rebuild; worst case someone re-sees their backlog once.
            conn.execute("DROP TABLE inbox_watermarks")
            conn.executescript(SCHEMA)
        conn.execute("CREATE INDEX IF NOT EXISTS idx_tickets_project ON tickets(project)")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_tickets_team ON tickets(team)")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_tickets_assignee ON tickets(assignee)")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_tickets_blocked_by ON tickets(blocked_by)")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_tickets_blocked_on ON tickets(blocked_on)")
        conn.execute("CREATE UNIQUE INDEX IF NOT EXISTS idx_tickets_ticket_key ON tickets(ticket_key) WHERE ticket_key IS NOT NULL")
        conn.commit()
        # TI-115: only take the write lock when there is something to backfill, so read-only
        # CLI starts never contend.
        if _backfill_needed(conn):
            conn.execute("BEGIN IMMEDIATE")
            _backfill_registries_and_keys(conn)
            conn.commit()


def resolve_project(conn, identifier):
    return conn.execute(
        "SELECT * FROM projects WHERE key = ? COLLATE NOCASE OR name = ? COLLATE NOCASE",
        (identifier, identifier),
    ).fetchone()


def _make_folder(folder):
    try:
        os.makedirs(folder, exist_ok=True)
    except OSError as e:
        raise TixError(f"couldn't create folder '{folder}': {e}")


def resolve_team(conn, identifier):
    return conn.execute("SELECT * FROM teams WHERE name = ? COLLATE NOCASE", (identifier,)).fetchone()


def add_project(name, folder="", key=None, create=True):
    """Register a project, or fix up an existing one's folder. create=False (the web API) only records
    the path: a request must not be able to make directories on this machine.

    TI-88: re-running this on an existing name used to
    silently ignore a changed --folder and return the stale row -- CLI still
    printed "registered project ..." as if it had taken effect. `add` is now
    the same command you use to fix a moved folder, and always says which of
    the three things actually happened (created / updated / unchanged) via
    result["_state"], rather than reporting "registered" regardless."""
    if not folder:
        raise TixError(
            "folder is required — where does this project's context/files/downloads live? "
            "An absolute path, e.g. /home/you/Projects/my-project. Doesn't need to be a codebase; "
            "every project gets one."
        )
    if not os.path.isabs(folder):
        raise TixError(f"folder must be an absolute path, got '{folder}'")
    with session(write=True) as conn:
        existing = conn.execute("SELECT * FROM projects WHERE name = ? COLLATE NOCASE", (name,)).fetchone()
        if existing:
            existing = dict(existing)
            if key and key.upper() != existing["key"]:
                raise TixError(
                    f"project '{name}' already exists with key '{existing['key']}' -- changing a "
                    f"project's key would invalidate every ticket key already using it, so that's "
                    f"not supported here. Pick a different name if you meant a separate project."
                )
            if existing.get("folder") == folder:
                existing["_state"] = "unchanged"
                return existing
            if create:
                _make_folder(folder)
            conn.execute("UPDATE projects SET folder = ? WHERE key = ?", (folder, existing["key"]))
            existing["folder"] = folder
            existing["_state"] = "updated"
            return existing
        taken = {r["key"] for r in conn.execute("SELECT key FROM projects")}
        if key:
            key = key.upper()
            if key in taken:
                raise TixError(f"key '{key}' is already used by another project")
        else:
            key = _derive_key(name, taken)
        if create:
            _make_folder(folder)
        conn.execute("INSERT INTO projects (key, name, next_seq, folder, created_at) VALUES (?, ?, 1, ?, ?)",
                     (key, name, folder, now()))
    return {"key": key, "name": name, "next_seq": 1, "folder": folder, "_state": "created"}


def rename_project(identifier, new_name):
    """Change a project's display name. The key is never touched here — there's no
    parameter for it — so a rename can't accidentally invalidate ticket keys that are
    already referenced elsewhere (docs, commit messages, other tickets)."""
    with session(write=True) as conn:
        proj = resolve_project(conn, identifier)
        if not proj:
            raise TixError(f"no such project '{identifier}'")
        clash = conn.execute(
            "SELECT 1 FROM projects WHERE name = ? COLLATE NOCASE AND key != ?", (new_name, proj["key"])
        ).fetchone()
        if clash:
            raise TixError(f"a project named '{new_name}' already exists")
        conn.execute("UPDATE projects SET name = ? WHERE key = ?", (new_name, proj["key"]))
        conn.execute("UPDATE tickets SET project = ? WHERE project = ? COLLATE NOCASE", (new_name, proj["name"]))
    return {"key": proj["key"], "name": new_name}


def set_project_folder(identifier, folder, create=True):
    """Point an existing project at a new folder (TI-90). Looks the project up by key or
    name, so unlike `project add` you don't have to re-type its full name. Key and
    tickets are untouched. Creates the folder unless create=False."""
    if not folder or not os.path.isabs(folder):
        raise TixError(f"folder must be an absolute path, got '{folder}'")
    with session(write=True) as conn:
        proj = resolve_project(conn, identifier)
        if not proj:
            raise TixError(f"no such project '{identifier}'")
        if create:
            _make_folder(folder)
        conn.execute("UPDATE projects SET folder = ? WHERE key = ?", (folder, proj["key"]))
    return {"key": proj["key"], "name": proj["name"], "old_folder": proj["folder"], "folder": folder}


def list_projects_registry():
    with session() as conn:
        rows = conn.execute(
            "SELECT p.key, p.name, p.folder, COUNT(t.id) AS ticket_count FROM projects p "
            "LEFT JOIN tickets t ON t.project = p.name COLLATE NOCASE "
            "GROUP BY p.key ORDER BY p.name"
        ).fetchall()
    return [dict(r) for r in rows]


def add_team(name):
    with session(write=True) as conn:
        existing = conn.execute("SELECT * FROM teams WHERE name = ? COLLATE NOCASE", (name,)).fetchone()
        if existing:
            return dict(existing)
        conn.execute("INSERT INTO teams (name, created_at) VALUES (?, ?)", (name, now()))
    return {"name": name}


def list_teams_registry():
    with session() as conn:
        rows = conn.execute(
            "SELECT te.name, COUNT(t.id) AS ticket_count FROM teams te "
            "LEFT JOIN tickets t ON t.team = te.name COLLATE NOCASE "
            "GROUP BY te.name ORDER BY te.name"
        ).fetchall()
    return [dict(r) for r in rows]


def resolve_ticket_id(identifier):
    """Accept either an internal integer id or a ticket_key like 'NS-1'. None if there is no such ticket."""
    s = str(identifier)
    with session() as conn:
        if re.fullmatch(r"[0-9]{1,18}", s):
            row = conn.execute("SELECT id FROM tickets WHERE id = ?", (int(s),)).fetchone()
        else:
            row = conn.execute("SELECT id FROM tickets WHERE ticket_key = ? COLLATE NOCASE", (s,)).fetchone()
    return row["id"] if row else None


def _missing_blocked_on(status, blocked_on):
    return status == "blocked" and not (blocked_on or "").strip()


def _check_blocked(status, blocked_on):
    if _missing_blocked_on(status, blocked_on):
        raise NeedsBlockedOn("a blocked ticket must say who or what it is blocked on (blocked_on): "
                             "a person or a ticket key")


NEEDS_NOTE = ("this ticket has no notes: add one saying what was done before closing it, "
              "or give a reason for closing it without one")


NEEDS_CRITERIA = """this ticket has no acceptance criteria, so it was not created. Add a section to the description saying
how someone can check it is done (on its own lines, with real line breaks):

## Acceptance Criteria
- <what someone can check>

A line starting "Done when: ..." also counts. An empty section or the unfilled template does not."""


def has_acceptance(desc):
    """True if desc has an '## Acceptance Criteria' section or a 'done when' / 'done-when' line with
    something written in it: unfilled template lines and empty bullets don't count."""
    desc = desc or ""
    for m in re.finditer(r"^\s*##\s+Acceptance Criteria\b|^[\s>*_-]*done[- ]when\b", desc,
                         re.IGNORECASE | re.MULTILINE):
        body = re.split(r"^[ \t]*#{1,2}[ \t]", desc[m.end():], maxsplit=1, flags=re.MULTILINE)[0]
        for line in body.splitlines():
            if any(p in line for p in ("[context]", "[action]", "[outcome]", "(Concrete and testable")):
                continue
            if re.search(r"[^\W\d_]", re.sub(r"\[[ xX]?\]", "", line)):
                return True
    return False


def _log_no_note_reason(conn, tid, reason, by, ts):
    conn.execute("INSERT INTO notes (ticket_id, author, text, created_at) VALUES (?, ?, ?, ?)",
                 (tid, by, f"closed without note: {reason.strip()}", ts))


def _check_parent(conn, tid, parent_id):
    """A ticket can't sit under itself, directly or further up: every ticket in such a loop would
    drop out of the tree views."""
    if parent_id is None:
        return
    # UNION (not UNION ALL) also ends the walk if older data already holds a loop higher up
    if conn.execute(
        "WITH RECURSIVE up(id) AS (SELECT ? UNION SELECT t.parent_id FROM tickets t JOIN up ON t.id = up.id "
        "WHERE t.parent_id IS NOT NULL) SELECT 1 FROM up WHERE id = ?", (parent_id, tid)).fetchone():
        raise TixError("a ticket can't be its own parent" if parent_id == tid else
                       "that parent is already underneath this ticket, so this would make a loop")


def add_ticket(type_, title, description="", status="todo", priority="med", parent_id=None,
               project="", team="", assignee="", model="", tags="", blocked_by=None, created_at=None, by="", blocked_on="",
               no_note_reason="", no_criteria_reason=""):
    """A new ticket needs acceptance criteria in its description (see has_acceptance), or
    no_criteria_reason, which is logged on it. It has no notes, so adding one already closed needs
    no_note_reason. Editing a ticket never asks for criteria."""
    if not project:
        raise TixError(
            "project is required. Pick an existing one (tix project list) or register a "
            "new one (tix project add \"name\")."
        )
    if not model:
        raise TixError(
            "model is required — which model is doing this work? (haiku/sonnet/opus, or the "
            "full model id). Pick it up front and use that model for the task."
        )
    _check_choices({"type": type_, "status": status, "priority": priority})
    assignee = norm_assignee(assignee)
    blocked_on = norm_blocked_on(blocked_on)
    _check_blocked(status, blocked_on)
    missing_criteria = not has_acceptance(description)
    if missing_criteria and not (no_criteria_reason or "").strip():
        raise NeedsCriteria(NEEDS_CRITERIA)
    closing = status in CLOSED_STATUSES
    if closing and not (no_note_reason or "").strip():
        raise NeedsNote(NEEDS_NOTE)
    with session(write=True) as conn:
        ticket_key = None
        if project:
            proj = resolve_project(conn, project)
            if not proj:
                raise TixError(f"no such project '{project}'. Register it first: tix project add \"{project}\"")
            project = proj["name"]
            ticket_key = f"{proj['key']}-{proj['next_seq']}"
            conn.execute("UPDATE projects SET next_seq = next_seq + 1 WHERE key = ?", (proj["key"],))
        if team:
            te = resolve_team(conn, team)
            if not te:
                raise TixError(f"no such team '{team}'. Register it first: tix team add \"{team}\"")
            team = te["name"]
        ts = created_at or now()
        cur = conn.execute(
            "INSERT INTO tickets (ticket_key, type, title, description, status, priority, parent_id, blocked_by, blocked_on, project, team, assignee, model, tags, created_at, updated_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (ticket_key, type_, title, description, status, priority, parent_id, blocked_by, blocked_on, project, team, assignee, model, tags, ts, ts),
        )
        tid = cur.lastrowid
        if assignee or parent_id:  # parent_id: so watchers of the parent (TI-99) see new children
            conn.execute(
                "INSERT INTO ticket_events (ticket_id, field, old_value, new_value, author, created_at) "
                "VALUES (?, 'created', NULL, ?, ?, ?)",
                (tid, title, by, ts),
            )
        if missing_criteria:
            # its own kind, so it doesn't count as the note a ticket needs before it can be closed
            conn.execute("INSERT INTO notes (ticket_id, author, text, created_at, kind) VALUES (?, ?, ?, ?, 'no_criteria')",
                         (tid, by, f"created without acceptance criteria: {no_criteria_reason.strip()}", ts))
        if closing:
            _log_no_note_reason(conn, tid, no_note_reason, by, ts)
    return tid


def list_tickets(status=None, type_=None, priority=None, parent_id=None, project=None, team=None, assignee=None, model=None, blocked_by=None, blocked_on=None, search=None):
    """Filters combine with AND. search: every term must appear somewhere (see _search_where)."""
    with session() as conn:
        q = ("SELECT t.*, p.ticket_key AS parent_key, b.ticket_key AS blocked_by_key FROM tickets t "
             "LEFT JOIN tickets p ON p.id = t.parent_id "
             "LEFT JOIN tickets b ON b.id = t.blocked_by WHERE 1=1")
        params = []
        if status:
            q += " AND t.status = ?"
            params.append(status)
        if type_:
            q += " AND t.type = ?"
            params.append(type_)
        if priority:
            q += " AND t.priority = ?"
            params.append(priority)
        if parent_id is not None:
            q += " AND t.parent_id = ?"
            params.append(parent_id)
        if project:
            proj = resolve_project(conn, project)
            q += " AND t.project = ?"
            params.append(proj["name"] if proj else project)
        if team:
            te = resolve_team(conn, team)
            q += " AND t.team = ?"
            params.append(te["name"] if te else team)
        if assignee:
            q += " AND LOWER(t.assignee) = ?"
            params.append(norm_assignee(assignee))
        if model:
            q += " AND t.model = ?"
            params.append(model)
        if blocked_by is not None:
            q += " AND t.blocked_by = ?"
            params.append(blocked_by)
        if blocked_on:
            q += " AND LOWER(t.blocked_on) = LOWER(?)"
            params.append(norm_blocked_on(blocked_on))
        if search:
            conn.create_function("has", 2, lambda value, term: term in (value or "").casefold(), deterministic=True)
            where, terms = _search_where(search)
            q += where
            params += terms
        q += f" ORDER BY {PRIORITY_ORDER}, t.id ASC"
        rows = conn.execute(q, params).fetchall()
    return [dict(r) for r in rows]


def _read_ticket(conn, tid):
    row = conn.execute(
        "SELECT t.*, p.ticket_key AS parent_key, b.ticket_key AS blocked_by_key FROM tickets t "
        "LEFT JOIN tickets p ON p.id = t.parent_id "
        "LEFT JOIN tickets b ON b.id = t.blocked_by WHERE t.id = ?",
        (tid,),
    ).fetchone()
    return dict(row) if row else None


def get_ticket(tid):
    with session() as conn:
        return _read_ticket(conn, tid)


def update_ticket(tid, by="", append_desc=None, no_note_reason="", expected_updated_at=None, **fields):
    """Change `fields` on one ticket. Every rule is checked here, inside the write lock, so the CLI
    and the web API can't differ. The closing and blocked rules refuse a change that would CREATE the
    problem; a ticket that already had it can still be edited.

    append_desc is added to whatever the description is at that moment. expected_updated_at: refuse
    (Conflict) if the ticket has changed since the caller read that value."""
    if not fields and append_desc is None:
        return get_ticket(tid)
    _check_choices(fields)
    if "assignee" in fields:
        fields["assignee"] = norm_assignee(fields["assignee"])
    if "blocked_on" in fields:
        fields["blocked_on"] = norm_blocked_on(fields["blocked_on"])
    with session(write=True) as conn:
        before = conn.execute("SELECT * FROM tickets WHERE id = ?", (tid,)).fetchone()
        if not before:
            raise TixError(f"no such ticket 'id={tid}'")
        if expected_updated_at is not None and before["updated_at"] != expected_updated_at:
            raise Conflict("this ticket was changed by someone else since you opened it; nothing was saved")
        if append_desc is not None:
            current = before["description"] or ""
            fields["description"] = f"{current}\n\n{append_desc}" if current else append_desc
        # project/model are required-going-forward fields, but plenty of tickets predate them
        # and already sit at ''. Only block an actual CLEAR (had a value, now doesn't) — an
        # already-empty field staying empty in a full-object PATCH (the web UI's save()) is a
        # no-op, not a clear, so just drop it rather than erroring on every legacy-ticket edit.
        for sticky in ("project", "model"):
            if sticky in fields and not fields[sticky]:
                if before[sticky]:
                    raise TixError(f"{sticky} can't be cleared — change it to a different {sticky} instead.")
                del fields[sticky]
        if not fields:
            return get_ticket(tid)
        if "parent_id" in fields:
            _check_parent(conn, tid, fields["parent_id"])
        after = {**dict(before), **fields}
        if not _missing_blocked_on(before["status"], before["blocked_on"]):
            _check_blocked(after["status"], after["blocked_on"])
        closing_unnoted = (after["status"] in CLOSED_STATUSES and before["status"] not in CLOSED_STATUSES
                           and not conn.execute("SELECT 1 FROM notes WHERE ticket_id = ? AND kind != 'no_criteria' LIMIT 1", (tid,)).fetchone())
        if closing_unnoted and not (no_note_reason or "").strip():
            raise NeedsNote(NEEDS_NOTE)
        for sha_field in ("staging_sha", "prod_sha"):
            if sha_field in fields:
                fields[sha_field] = norm_sha(fields[sha_field], sha_field)
        if fields.get("project"):
            proj = resolve_project(conn, fields["project"])
            if not proj:
                raise TixError(f"no such project '{fields['project']}'. Register it first: tix project add \"{fields['project']}\"")
            fields["project"] = proj["name"]
            if not before["ticket_key"]:
                fields["ticket_key"] = f"{proj['key']}-{proj['next_seq']}"
                conn.execute("UPDATE projects SET next_seq = next_seq + 1 WHERE key = ?", (proj["key"],))
        if fields.get("team"):
            te = resolve_team(conn, fields["team"])
            if not te:
                raise TixError(f"no such team '{fields['team']}'. Register it first: tix team add \"{fields['team']}\"")
            fields["team"] = te["name"]
        changed = {k: v for k, v in fields.items() if before[k] != v}
        fields["updated_at"] = now_exact()
        set_clause = ", ".join(f"{k} = ?" for k in fields)
        params = list(fields.values()) + [tid]
        conn.execute(f"UPDATE tickets SET {set_clause} WHERE id = ?", params)
        ts = now()
        for field, new_value in changed.items():
            conn.execute(
                "INSERT INTO ticket_events (ticket_id, field, old_value, new_value, author, created_at) "
                "VALUES (?, ?, ?, ?, ?, ?)",
                (tid, field, before[field], new_value, by, ts),
            )
        if closing_unnoted:
            _log_no_note_reason(conn, tid, no_note_reason, by, ts)
    return get_ticket(tid)


def delete_ticket(tid, by):
    """Moves the ticket, with its notes, history and watchers, into deleted_tickets. Its key is never
    given out again. Refuses (TixError) while other tickets still point at this one."""
    if not (by or "").strip():
        raise TixError("say who is deleting this ticket")
    with session(write=True) as conn:
        ticket = _read_ticket(conn, tid)
        if not ticket:
            raise TixError(f"no such ticket 'id={tid}'")
        for column, problem, fix in (
            ("parent_id", "it still has child tickets", "Delete them or give them another parent first."),
            ("blocked_by", "other tickets are marked as blocked by it", "Clear their blocked-by first."),
        ):
            keys = [r["k"] for r in conn.execute(
                f"SELECT COALESCE(ticket_key, '#' || id) AS k FROM tickets WHERE {column} = ? AND id != ? ORDER BY id",
                (tid, tid))]
            if keys:
                shown = ", ".join(keys[:5]) + (f" and {len(keys) - 5} more" if len(keys) > 5 else "")
                raise TixError(f"can't delete this ticket: {problem} ({shown}). {fix}")
        record = {"ticket": ticket}
        for name, sql in (("notes", "SELECT * FROM notes WHERE ticket_id = ? ORDER BY id"),
                          ("events", "SELECT * FROM ticket_events WHERE ticket_id = ? ORDER BY id"),
                          ("watches", "SELECT * FROM watches WHERE ticket_id = ?")):
            record[name] = [dict(r) for r in conn.execute(sql, (tid,))]
        conn.execute("INSERT INTO deleted_tickets (ticket_id, ticket_key, title, deleted_by, deleted_at, record) "
                     "VALUES (?, ?, ?, ?, ?, ?)",
                     (tid, ticket["ticket_key"], ticket["title"], by.strip(), now(), json.dumps(record, ensure_ascii=False)))
        conn.execute("DELETE FROM tickets WHERE id = ?", (tid,))


def list_deleted():
    """Who deleted what and when, newest first."""
    with session() as conn:
        rows = conn.execute("SELECT ticket_id, ticket_key, title, deleted_by, deleted_at FROM deleted_tickets "
                            "ORDER BY id DESC").fetchall()
    return [dict(r) for r in rows]


def get_deleted(identifier):
    """The kept record of a deleted ticket, by key or old id: deleted_by, deleted_at, and `record` with the
    full ticket, notes, events and watches. None if no such ticket was deleted."""
    s = str(identifier)
    column = "ticket_id" if re.fullmatch(r"[0-9]{1,18}", s) else "ticket_key"
    with session() as conn:
        row = conn.execute(f"SELECT * FROM deleted_tickets WHERE {column} = ? COLLATE NOCASE ORDER BY id DESC LIMIT 1",
                           (int(s) if column == "ticket_id" else s,)).fetchone()
    return {**dict(row), "record": json.loads(row["record"])} if row else None


def _search_terms(text):
    """Split a search into words; a "double-quoted phrase" stays together as one term."""
    terms = [phrase or word for phrase, word in re.findall(r'"([^"]*[^"\s][^"]*)"|(\S+)', text)]
    return list(dict.fromkeys(t.casefold() for t in terms))


def _search_where(text):
    """SQL and parameters for: every term appears somewhere, in any order and any mix of fields and
    notes, case-insensitive, taken literally (no wildcards). Needs the has() function."""
    columns = ("title", "description", "tags", "project", "team", "assignee", "ticket_key", "model")
    one = (" AND (" + " OR ".join(f"has(t.{c}, ?)" for c in columns) +
           " OR EXISTS (SELECT 1 FROM notes n WHERE n.ticket_id = t.id AND has(n.text, ?)))")
    terms = _search_terms(text)
    return one * len(terms), [t for t in terms for _ in range(len(columns) + 1)]


def search_tickets(text):
    return list_tickets(search=text)


def add_note(ticket_id, text, author="", created_at=None, kind="note", decided_by="", channel=""):
    with session(write=True) as conn:
        exists = conn.execute("SELECT 1 FROM tickets WHERE id = ?", (ticket_id,)).fetchone()
        if not exists:
            raise TixError(f"no such ticket 'id={ticket_id}'")
        ts = created_at or now()
        cur = conn.execute(
            "INSERT INTO notes (ticket_id, author, text, created_at, kind, decided_by, channel) "
            "VALUES (?, ?, ?, ?, ?, ?, ?)",
            (ticket_id, author, text, ts, kind, decided_by, channel),
        )
        conn.execute("UPDATE tickets SET updated_at = ? WHERE id = ?", (now_exact(), ticket_id))
        nid = cur.lastrowid
    return nid


def list_notes(ticket_id):
    with session() as conn:
        rows = conn.execute(
            "SELECT * FROM notes WHERE ticket_id = ? ORDER BY id ASC", (ticket_id,)
        ).fetchall()
    return [dict(r) for r in rows]


def list_decisions(project=None, search=None):
    """TI-100: decision notes (kind='decision'), newest first. project filters on the ticket's
    project (name or key); search is a case-insensitive substring match on the verbatim text."""
    with session() as conn:
        q = ("SELECT n.id, n.created_at, n.author, n.text, n.decided_by, n.channel, "
             "t.ticket_key, t.title, t.project FROM notes n JOIN tickets t ON t.id = n.ticket_id "
             "WHERE n.kind = 'decision'")
        params = []
        if project:
            proj = resolve_project(conn, project)
            q += " AND t.project = ?"
            params.append(proj["name"] if proj else project)
        q += " ORDER BY n.created_at DESC, n.id DESC"
        rows = [dict(r) for r in conn.execute(q, params).fetchall()]
    if search:
        needle = search.casefold()
        rows = [r for r in rows if needle in r["text"].casefold()]
    return rows


def recent_activity(limit=20, project=None, team=None, status=None, type_=None, priority=None, assignee=None, model=None):
    """Recent history across all tickets: new tickets and notes, newest first.
    Filters combine with AND, same as list_tickets. Doesn't (yet) track field-level
    changes like status flips — just creation + notes."""
    with session() as conn:
        ticket_filter = ""
        params = []
        if project:
            proj = resolve_project(conn, project)
            ticket_filter += " AND t.project = ?"
            params.append(proj["name"] if proj else project)
        if team:
            te = resolve_team(conn, team)
            ticket_filter += " AND t.team = ?"
            params.append(te["name"] if te else team)
        if status:
            ticket_filter += " AND t.status = ?"
            params.append(status)
        if type_:
            ticket_filter += " AND t.type = ?"
            params.append(type_)
        if priority:
            ticket_filter += " AND t.priority = ?"
            params.append(priority)
        if assignee:
            ticket_filter += " AND LOWER(t.assignee) = ?"
            params.append(norm_assignee(assignee))
        if model:
            ticket_filter += " AND t.model = ?"
            params.append(model)
        rows = conn.execute(
            "SELECT 'created' AS kind, t.created_at AS ts, t.assignee AS author, "
            "t.ticket_key, t.title, t.title AS text "
            "FROM tickets t WHERE 1=1" + ticket_filter +
            " UNION ALL "
            "SELECT 'note' AS kind, n.created_at AS ts, n.author, "
            "t.ticket_key, t.title, n.text "
            "FROM notes n JOIN tickets t ON t.id = n.ticket_id WHERE 1=1" + ticket_filter +
            " ORDER BY ts DESC LIMIT ?",
            params + params + [limit],
        ).fetchall()
    return [dict(r) for r in rows]


def _watermark(conn, assignee):
    row = conn.execute(
        "SELECT last_event_id, last_note_id FROM inbox_watermarks WHERE assignee = ? COLLATE NOCASE",
        (assignee,),
    ).fetchone()
    return (row["last_event_id"], row["last_note_id"]) if row else (0, 0)


def _mentions(text, name):
    """True if `text` contains an @name mention of `name` as a whole token (not a
    substring of a longer handle) — e.g. '@ann' matches, '@annabel' doesn't."""
    if not text or not name:
        return False
    return re.search(rf"(?<!\w)@{re.escape(name)}(?!\w)", text, re.IGNORECASE) is not None


def latest_ids():
    """(newest event id, newest note id). Read this BEFORE get_inbox and pass it as `upto`: anything
    that arrives in between then stays for the next read instead of being marked seen unshown."""
    with session() as conn:
        return tuple(conn.execute("SELECT (SELECT COALESCE(MAX(id), 0) FROM ticket_events), "
                                  "(SELECT COALESCE(MAX(id), 0) FROM notes)").fetchone())


def get_inbox(assignee, readonly=False, since_note_id=None, upto=None):
    """Unseen items for `assignee` since their watermark, excluding entries they
    authored themselves: field updates on tickets assigned to them, plus notes that
    are either on a ticket assigned to them OR @mention them by name anywhere (own
    ticket or not — a mention is a direct flag, independent of assignment). Watermark
    is an id cursor, not a timestamp — avoids missing same-second events. Does not
    consume the watermark — call mark_inbox_seen() for that.

    readonly=True uses a mode=ro connection (the `inbox --peek` path). since_note_id=N
    narrows to NOTES with id > N (events dropped: they have their own id space); it can
    only shrink the set, never widen it past the agent's own watermark. upto=(event id, note id)
    leaves out anything newer.

    Oldest first. Events and notes each stay in id order even where a note is backdated, so
    showing only the first N always leaves a clean remainder for mark_inbox_seen()."""
    with session(readonly=readonly) as conn:
        last_event_id, last_note_id = _watermark(conn, assignee)
        if since_note_id is not None:
            last_note_id = max(last_note_id, since_note_id)
        rows = conn.execute(
            "SELECT 'event' AS kind, e.id AS row_id, e.created_at AS ts, e.author, t.ticket_key, t.title, "
            "e.field, e.old_value, e.new_value, NULL AS text, t.assignee AS ticket_assignee, "
            "(SELECT p.ticket_key FROM tickets p WHERE p.id = t.parent_id) AS parent_key "
            "FROM ticket_events e JOIN tickets t ON t.id = e.ticket_id "
            "WHERE (t.assignee = ? COLLATE NOCASE OR (e.field = 'created' AND t.parent_id IN "
            "(SELECT w.ticket_id FROM watches w WHERE w.watcher = ?))) AND e.id > ? "
            "UNION ALL "
            "SELECT 'note' AS kind, n.id AS row_id, n.created_at AS ts, n.author, t.ticket_key, t.title, "
            "NULL AS field, NULL AS old_value, NULL AS new_value, n.text, t.assignee AS ticket_assignee, NULL AS parent_key "
            "FROM notes n JOIN tickets t ON t.id = n.ticket_id "
            "WHERE n.id > ? "
            "ORDER BY row_id ASC",
            (assignee, assignee, last_event_id, last_note_id),
        ).fetchall()
    if upto is not None:
        rows = [r for r in rows if r["row_id"] <= upto[0 if r["kind"] == "event" else 1]]
    rows = heapq.merge([r for r in rows if r["kind"] == "event"], [r for r in rows if r["kind"] == "note"],
                       key=lambda r: r["ts"])
    result = []
    for r in rows:
        d = dict(r)
        if d["author"] and d["author"].strip().lower() == assignee.strip().lower():
            continue
        if d["kind"] == "event":
            if since_note_id is None:
                result.append(d)
            continue
        own_ticket = d["ticket_assignee"] and d["ticket_assignee"].strip().lower() == assignee.strip().lower()
        mentioned = _mentions(d["text"], assignee)
        if not (own_ticket or mentioned):
            continue
        d["mentioned"] = mentioned and not own_ticket
        result.append(d)
    return result


def watch_ticket(watcher, tid):
    """Subscribe `watcher` to new children of ticket `tid` (they show up in their inbox)."""
    watcher = norm_assignee(watcher)
    with session(write=True) as conn:
        if not conn.execute("SELECT 1 FROM tickets WHERE id = ?", (tid,)).fetchone():
            raise TixError(f"no such ticket 'id={tid}'")
        conn.execute("INSERT OR IGNORE INTO watches (watcher, ticket_id) VALUES (?, ?)", (watcher, tid))


def unwatch_ticket(watcher, tid):
    with session(write=True) as conn:
        cur = conn.execute("DELETE FROM watches WHERE watcher = ? AND ticket_id = ?", (norm_assignee(watcher), tid))
    return cur.rowcount > 0


def list_watches(watcher):
    with session() as conn:
        rows = conn.execute(
            "SELECT t.ticket_key, t.title FROM watches w JOIN tickets t ON t.id = w.ticket_id "
            "WHERE w.watcher = ? ORDER BY t.id", (norm_assignee(watcher),)).fetchall()
    return [dict(r) for r in rows]


def count_inbox(assignee):
    if not assignee:
        return 0
    return len(get_inbox(assignee))


def mark_inbox_seen(assignee, upto, unshown=()):
    """Mark everything up to `upto` (from latest_ids()) as seen, except the `unshown` rest of a
    get_inbox() result, which stays for next time. Never moves backwards."""
    event_id, note_id = (
        min([it["row_id"] - 1 for it in unshown if it["kind"] == kind] + [newest])
        for kind, newest in zip(("event", "note"), upto))
    with session(write=True) as conn:
        conn.execute(
            "INSERT INTO inbox_watermarks (assignee, last_event_id, last_note_id) VALUES (?, ?, ?) "
            "ON CONFLICT(assignee) DO UPDATE SET last_event_id = MAX(last_event_id, excluded.last_event_id), "
            "last_note_id = MAX(last_note_id, excluded.last_note_id)",
            (assignee, event_id, note_id),
        )


def dashboard_stats():
    """Counts and a per-assignee leaderboard for the web dashboard. Leaderboard is
    keyed off each ticket's current status (open vs done) and assignee -- simple
    current-state read, not an event-history reconstruction, so a ticket that
    bounced done -> reopened -> done again is counted once, at its current state,
    not per transition."""
    with session() as conn:
        status_counts = {r["status"]: r["n"] for r in conn.execute(
            "SELECT status, COUNT(*) AS n FROM tickets GROUP BY status")}
        total = sum(status_counts.values())
        open_count = sum(n for st, n in status_counts.items() if st not in CLOSED_STATUSES)
        done_count = status_counts.get("done", 0)
        blocked_count = status_counts.get("blocked", 0)
        staging_count = status_counts.get("on_staging", 0)

        by_project = [dict(r) for r in conn.execute(
            "SELECT COALESCE(NULLIF(project, ''), '(none)') AS project, COUNT(*) AS n "
            "FROM tickets WHERE status NOT IN ('in_prod','done') GROUP BY project ORDER BY n DESC, project ASC"
        )]

        leaderboard = [dict(r) for r in conn.execute(
            "SELECT assignee, "
            "SUM(CASE WHEN status NOT IN ('in_prod','done') THEN 1 ELSE 0 END) AS open_all, "
            "SUM(CASE WHEN status IN ('in_prod','done') THEN 1 ELSE 0 END) AS done_all "
            "FROM tickets WHERE assignee != '' "
            "GROUP BY assignee COLLATE NOCASE ORDER BY done_all DESC, assignee ASC"
        )]

        by_model = [dict(r) for r in conn.execute(
            "SELECT COALESCE(NULLIF(model, ''), '(none)') AS model, COUNT(*) AS n "
            "FROM tickets GROUP BY model ORDER BY n DESC, model ASC"
        )]

    return {
        "total": total, "open": open_count, "done": done_count, "blocked": blocked_count, "on_staging": staging_count,
        "by_project": by_project, "leaderboard": leaderboard, "by_model": by_model,
    }
