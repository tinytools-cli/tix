#!/usr/bin/env python3
import hashlib
import json
import os
import re
import shlex
import stat
import sys
import urllib.request
from datetime import datetime, timedelta, timezone
from importlib.metadata import PackageNotFoundError, version as pkg_version
from pathlib import Path

import click

from . import db as tixdb

# TI-124: `init` and `doctor` must see the DB as it is (doctor never writes; init reports
# whether it created it), so they skip the implicit create-on-import.
if not (len(sys.argv) > 1 and sys.argv[1] in ("init", "doctor", "--version")):
    try:
        tixdb.init_db()
    except tixdb.TixError as e:
        sys.exit(f"tix: {e}")

UPDATE_CACHE = Path.home() / ".tix" / "update-check.json"

# TI-122: warn (never block) when opus is declared on a ticket whose description is shorter than this.
OPUS_SHORT_DESC_CHARS = 200
# TI-112: story/task/bug without an Acceptance Criteria section / done-when line. Warning only for now;
# flip to True to make `tix add` reject instead.
AC_MISSING_IS_ERROR = False
AC_CHECKED_TYPES = ("story", "task", "bug")
# TI-121: shown when closing a ticket that has no notes.
NOTE_TEMPLATE = """\
cannot close a ticket with no note. Add one first (tix note add <KEY> "..."), covering:
  1. What you actually did
  2. Where the output is (absolute paths, commits, ticket keys)
  3. What you found (findings, constraints, dead ends)
  4. What you did NOT do, and why
  5. Open questions for the human
Or, if there is truly nothing to say: --no-note-reason "<why>" (logged as a note on the ticket)."""


def _version_tuple(v):
    try:
        return tuple(int(p) for p in v.split("."))
    except ValueError:
        return (0,)


def _check_for_update():
    """Return (latest, installed) when it's time to NOTIFY about a pending update,
    None otherwise. Two separate throttles, easy to conflate:

    1. THE NETWORK CHECK -- at most one ATTEMPT every 24h (cache["last_checked"]),
       successful or not: retrying a failed one would cost an offline user the
       3 s timeout on every command. Independent of whether we've already told
       anyone about the result. $TIX_NO_UPDATE_CHECK=1 turns all of this off.
    2. THE NOTIFICATION -- fires once when a new version first appears, once
       more ~2 days later if still not upgraded, then goes quiet on that
       version forever (tell the human, ask if they
       want it, remind once, then stop nagging). A genuinely newer release
       resets the two-strike count; upgrading clears it outright.

    Never raises: a broken update check must never break the command someone's
    actually trying to run."""
    if os.environ.get("TIX_NO_UPDATE_CHECK", "0") not in ("", "0"):
        return None
    try:
        installed = pkg_version("tix")
    except PackageNotFoundError:
        return None

    now = datetime.now(timezone.utc)
    cache = {}
    if UPDATE_CACHE.exists():
        try:
            cache = json.loads(UPDATE_CACHE.read_text())
        except Exception:
            cache = {}

    latest = cache.get("latest")
    last_checked = cache.get("last_checked")
    stale = True
    if last_checked:
        try:
            stale = now - datetime.fromisoformat(last_checked) >= timedelta(hours=24)
        except Exception:
            stale = True

    if stale:
        cache["last_checked"] = now.isoformat()
        try:
            req = urllib.request.Request(
                "https://api.github.com/repos/tinytools-cli/tix/releases/latest",
                headers={"Accept": "application/vnd.github+json"},
            )
            with urllib.request.urlopen(req, timeout=3) as resp:
                fetched = json.loads(resp.read()).get("tag_name", "").lstrip("v")
            if fetched:
                latest = fetched
                cache["latest"] = latest
        except Exception:
            pass  # keep whatever `latest` the cache already had, if any

    notify = cache.get("notify") or {}
    fire = False
    if not latest or _version_tuple(latest) <= _version_tuple(installed):
        # up to date (or the human already upgraded) -- clear so the next
        # real release starts its own fresh two-strike cycle
        if notify:
            cache["notify"] = {}
    elif notify.get("version") != latest:
        # first time this specific version has been seen
        cache["notify"] = {"version": latest, "first_notified_at": now.isoformat(), "reminders_sent": 1}
        fire = True
    elif notify.get("reminders_sent", 0) < 2:
        try:
            due = now - datetime.fromisoformat(notify["first_notified_at"]) >= timedelta(days=2)
        except Exception:
            due = False
        if due:
            cache["notify"] = {**notify, "reminders_sent": 2}
            fire = True
    # else: already reminded twice about this version -- stay quiet

    try:
        UPDATE_CACHE.parent.mkdir(parents=True, exist_ok=True)
        UPDATE_CACHE.write_text(json.dumps(cache))
    except Exception:
        pass

    return (latest, installed) if fire else None


INBOX_NUDGE_STATE = Path.home() / ".tix" / "inbox-nudge.json"
INBOX_NUDGE_EVERY = timedelta(minutes=5)


def _inbox_nudge_due(agent, n):
    """TI-102a: the 'N ticket(s) changed' line used to print on EVERY command. Now:
    TIX_INBOX_NUDGE=1 forces it every time (agents that rely on it), =0 silences it;
    otherwise it is shown only on an interactive terminal (stdout is a TTY), and then only
    when the count changed since last shown or 5 minutes have passed. Never raises."""
    mode = os.environ.get("TIX_INBOX_NUDGE", "")
    if mode == "1":
        return True
    if mode == "0" or not sys.stdout.isatty():
        return False
    now = datetime.now(timezone.utc)
    try:
        state = json.loads(INBOX_NUDGE_STATE.read_text())
    except Exception:
        state = {}
    last = state.get(agent) or {}
    try:
        recent = now - datetime.fromisoformat(last["at"]) < INBOX_NUDGE_EVERY
    except Exception:
        recent = False
    if recent and last.get("count") == n:
        return False
    state[agent] = {"count": n, "at": now.isoformat()}
    try:
        INBOX_NUDGE_STATE.parent.mkdir(parents=True, exist_ok=True)
        INBOX_NUDGE_STATE.write_text(json.dumps(state))
    except Exception:
        pass
    return True


# 5.2: how much `list`, `search` and `inbox` print before pointing at --all.
DEFAULT_LIMIT = 50
NOTE_PREVIEW_CHARS = 500


def _row_limit(show_all, parsed_by_scripts=False):
    """How many rows to print; None = all. $TIX_LIMIT sets the number everywhere (0 = no limit).

    `tix list` (parsed_by_scripts) is cut short only for a reader: a terminal, or an agent's shell
    tool, which captures to a file. Into a pipe it stays complete, because a script that silently
    lost rows would act on a wrong picture."""
    if show_all:
        return None
    try:
        return max(0, int(os.environ["TIX_LIMIT"])) or None
    except (KeyError, ValueError):
        pass
    if parsed_by_scripts and not sys.stdout.isatty():
        try:
            piped = stat.S_ISFIFO(os.fstat(sys.stdout.fileno()).st_mode)
        except (OSError, ValueError):
            piped = True
        if piped or not os.environ.get("CLAUDECODE"):
            return None
    return DEFAULT_LIMIT


def _keep(rows, limit):
    """Which rows survive the limit: every open ticket before any closed one, and the most recently
    updated of the closed ones. The order they print in does not change."""
    if limit is None or len(rows) <= limit:
        return rows
    open_ = [t for t in rows if t["status"] not in tixdb.CLOSED_STATUSES]
    closed = sorted((t for t in rows if t["status"] in tixdb.CLOSED_STATUSES),
                    key=lambda t: t["updated_at"], reverse=True)
    kept = {t["id"] for t in (open_ + closed)[:limit]}
    return [t for t in rows if t["id"] in kept]


def _echo_more(total, limit, hint):
    """The "there is more" line. On stderr, so it can never be read as a row."""
    if limit is not None and total > limit:
        click.echo(f"{total - limit} more, use {hint}", err=True)


def _clip(text, width):
    text = str(text)
    return text if len(text) <= width else f"{text[:width]}... (+{len(text) - width} chars)"


def _dash_is_stdin(value, option):
    """'-' means "read it from stdin", as in `note add`. Empty input is an error, so a broken pipe
    can't blank a field."""
    if value != "-":
        return value
    text = sys.stdin.read().rstrip("\n")
    if not text.strip():
        click.echo(f"{option} - got empty text on stdin -- nothing changed", err=True)
        raise SystemExit(1)
    return text


def resolve_by(by):
    """--by defaults to $TIX_AGENT (the identity tix inbox also nudges) so agents whose
    shell exports it don't have to repeat themselves on every add/update."""
    return by if by is not None else os.environ.get("TIX_AGENT", "")


def parse_created_at(value):
    """Accept a date or datetime string and normalize to the same format db.now() uses."""
    if value is None:
        return None
    try:
        dt = datetime.fromisoformat(value)
    except ValueError:
        raise click.BadParameter(
            f"'{value}' is not a valid date/time — use ISO format, e.g. 2026-08-15 or 2026-08-15T09:30:00"
        )
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc).isoformat(timespec="seconds")


DEFAULT_DISPLAY_TZ = "UTC"


def display_tz():
    """Timezone timestamps are DISPLAYED in (TI-102d). Storage stays UTC. Order: $TIX_TZ,
    then $TZ, then UTC. An unknown name falls back to the
    default rather than breaking the command. TIX_TZ=UTC shows the stored values as-is."""
    from zoneinfo import ZoneInfo
    for name in (os.environ.get("TIX_TZ"), os.environ.get("TZ"), DEFAULT_DISPLAY_TZ):
        if name:
            try:
                return ZoneInfo(name)
            except Exception:
                continue
    return timezone.utc


def fmt_ts(value):
    """Stored UTC ISO timestamp -> same ISO format in the display timezone (offset included,
    so it stays unambiguous and machine-parseable). Anything unparseable is returned as-is."""
    if not value or not isinstance(value, str):
        return value
    try:
        dt = datetime.fromisoformat(value)
    except ValueError:
        return value
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(display_tz()).isoformat(timespec="seconds")


def fmt_row(t):
    key = t.get("ticket_key") or f"#{t['id']}"
    parent = f" ^{t.get('parent_key') or t['parent_id']}" if t["parent_id"] else ""
    blocked = f" !{t.get('blocked_by_key') or t['blocked_by']}" if t.get("blocked_by") else ""
    if t.get("blocked_on"):
        blocked += f" ⏳{t['blocked_on']}"
    tags = f" [{t['tags']}]" if t["tags"] else ""
    project = f"{t['project']:<12} " if t.get("project") else f"{'':<12} "
    team = f"{t['team']:<11} " if t.get("team") else f"{'':<11} "
    model = f" ({t['model']})" if t.get("model") else ""
    assignee = f" @{t['assignee']}" if t.get("assignee") else ""
    shas = "".join(f" {lbl}:{t[col][:7]}" for lbl, col in (("stg", "staging_sha"), ("prod", "prod_sha")) if t.get(col))
    return f"{key:<8} {project}{team}{t['type']:<7} {t['status']:<11} {t['priority']:<5} {t['title']}{parent}{blocked}{assignee}{model}{tags}{shas}"


def fmt_snippet(desc, width=120):
    """A one-line preview of a ticket's description, for search results that would
    otherwise be title-only even though the match may be in the description or a
    note. Collapses whitespace so a multi-paragraph description doesn't break the
    one-line-per-result output."""
    text = " ".join((desc or "").split())
    if not text:
        return None
    return text[:width] + ("..." if len(text) > width else "")


def _warn_opus_short(model, desc):
    """TI-122: warning only."""
    if (model or "").strip().lower() == "opus" and len((desc or "").strip()) < OPUS_SHORT_DESC_CHARS:
        click.echo("warning: opus declared on a short ticket: confirm it needs design/debug judgement", err=True)


def _has_acceptance(desc):
    """TI-112: an '## Acceptance Criteria' header or a 'done when' / 'done-when' line."""
    return bool(re.search(r"^\s*##\s+Acceptance Criteria\b|^[\s>*_-]*done[- ]when\b", desc or "",
                          re.IGNORECASE | re.MULTILINE))


def resolve_tid(identifier):
    tid = tixdb.resolve_ticket_id(identifier)
    if tid is None:
        gone = tixdb.get_deleted(identifier)
        hint = (f": deleted by {gone['deleted_by']} on {fmt_ts(gone['deleted_at'])}. "
                f"`tix show --deleted {identifier}` prints it") if gone else ""
        click.echo(f"no such ticket '{identifier}'{hint}", err=True)
        raise SystemExit(1)
    return tid


def die_on_tix_error(fn, *args, **kwargs):
    try:
        return fn(*args, **kwargs)
    except tixdb.NeedsNote:
        click.echo(NOTE_TEMPLATE, err=True)
        raise SystemExit(1)
    except tixdb.NeedsBlockedOn:
        click.echo("status blocked needs --blocked-on <person or ticket key> (e.g. --blocked-on alice, --blocked-on NS-3)", err=True)
        raise SystemExit(1)
    except tixdb.TixError as e:
        click.echo(str(e), err=True)
        raise SystemExit(1)


def _tix_version():
    try:
        return pkg_version("tix")
    except PackageNotFoundError:
        return "dev"


@click.group()
@click.version_option(version=_tix_version(), prog_name="tix")
@click.pass_context
def cli(ctx):
    """tix — minimal ticket tracker for humans and agents.

    \b
    Typical use:
      tix search "words"                 look for earlier work first
      tix add "title" --project WEB --model sonnet --assignee alice --desc "why; done when: ..."
      tix update WEB-1 --status in_progress
      tix note add WEB-1 "what was done, where, what was found"
      tix update WEB-1 --status done     needs a note first
      tix inbox                          what others changed on your tickets

    \b
    Rules the commands enforce:
      --project and --model are required on add. Register a project once:
        tix project add "Website" --key WEB --folder /absolute/path
      status blocked needs --blocked-on <person or ticket key>
      status done / in_prod needs a note, or --no-note-reason "why"

    \b
    Size: project = months; epic = weeks; story/task/bug/support = hours to a couple of
    days (put them under an epic with --parent).
    Model: the one that should do the work: haiku = triage, sonnet = ordinary work,
    opus = design and hard debugging, or a full model id.

    \b
    Environment: TIX_AGENT = your name (default author, whose inbox).
    TIX_LIMIT = rows shown by list/search/inbox (default 50, 0 = all).
    TIX_WEB_HOSTS = more host names the web page may be opened under.

    \b
    Run `tix <command> --help` for every option. Why these conventions:
    https://github.com/tinytools-cli/tix/blob/main/docs/CONVENTIONS.md
    """
    agent = os.environ.get("TIX_AGENT", "")
    if agent and ctx.invoked_subcommand not in ("inbox", "init", "doctor"):
        n = tixdb.count_inbox(agent)
        if n and _inbox_nudge_due(agent, n):
            click.echo(f"{n} ticket(s) changed — tix inbox", err=True)

    update = _check_for_update()
    if update:
        latest, installed = update
        click.echo(f"tix v{latest} is available (you have v{installed}) -- tell your human and ask "
                    "if they want it upgraded: https://github.com/tinytools-cli/tix/releases", err=True)


@cli.command()
@click.argument("title")
@click.option("--type", "type_", default="task", type=click.Choice(tixdb.TYPES),
              help="epic = weeks-to-a-month of work. story/task/bug/support = hours to a couple of days.")
@click.option("--desc", default="", help="'-' reads it from stdin. Lead with the one-line purpose, like a commit message subject -- "
                                          "'tix search' shows the first ~120 characters of this as a preview, "
                                          "so a vague opener means an agent can't tell relevance without opening it.")
@click.option("--status", default="todo", type=click.Choice(tixdb.STATUSES))
@click.option("--priority", default="med", type=click.Choice(tixdb.PRIORITIES))
@click.option("--parent", "parent", default=None, help="parent ticket key or id, usually an epic")
@click.option("--blocked-by", "blocked_by", default=None, help="ticket key or id this is stuck behind — a reference only, not enforced")
@click.option("--blocked-on", "blocked_on", default="", help="who/what this waits on: a person (alice) or a ticket key (NS-3). Structured, filterable via `tix list --blocked-on`.")
@click.option("--project", required=True, help="required — project name or key, must already be registered (tix project add)")
@click.option("--team", default="", help="team name — must already be registered (tix team add)")
@click.option("--assignee", default="")
@click.option("--model", required=True, help="required — haiku (triage/extraction) / sonnet (implementation) / opus (design/hard debugging), or a full model id. Decide before starting, use it for the task.")
@click.option("--tags", default="")
@click.option("--no-note-reason", "no_note_reason", default="", help="needed with --status done/in_prod: a new ticket has no notes, so say why it starts closed. Logged as a note.")
@click.option("--created-at", default=None, help="backdate the ticket's created/updated time (ISO date or datetime, e.g. 2026-08-15) — for importing history, not normal use")
@click.option("--by", default=None, help="who's creating this — defaults to $TIX_AGENT if set. Used to skip your own entries in your inbox, nothing else.")
def add(title, type_, desc, status, priority, parent, blocked_by, blocked_on, project, team, assignee, model, tags, no_note_reason, created_at, by):
    """Add a new ticket."""
    desc = _dash_is_stdin(desc, "--desc")
    parent_id = resolve_tid(parent) if parent else None
    blocked_by_id = resolve_tid(blocked_by) if blocked_by else None
    created_at = parse_created_at(created_at)
    by = resolve_by(by)
    if type_ in AC_CHECKED_TYPES and not _has_acceptance(desc):
        msg = (f"{type_} has no '## Acceptance Criteria' section (or 'done-when' line) in --desc: "
               "say how someone can check it is done")
        if AC_MISSING_IS_ERROR:
            click.echo("error: " + msg, err=True)
            raise SystemExit(1)
        click.echo("warning: " + msg, err=True)
    _warn_opus_short(model, desc)
    tid = die_on_tix_error(tixdb.add_ticket, type_, title, desc, status, priority, parent_id, project, team, assignee, model, tags, blocked_by_id, created_at, by, blocked_on, no_note_reason)
    t = tixdb.get_ticket(tid)
    click.echo(f"created {t['ticket_key'] or ('#' + str(tid))}")


@cli.command("list")
@click.option("--status", default=None, type=click.Choice(tixdb.STATUSES))
@click.option("--type", "type_", default=None, type=click.Choice(tixdb.TYPES))
@click.option("--priority", default=None, type=click.Choice(tixdb.PRIORITIES))
@click.option("--parent", default=None, help="parent ticket key or id")
@click.option("--blocked-by", "blocked_by", default=None, help="ticket key or id")
@click.option("--blocked-on", "blocked_on", default=None, help="person or ticket key the ticket waits on (case-insensitive), e.g. alice")
@click.option("--project", default=None)
@click.option("--team", default=None)
@click.option("--assignee", default=None)
@click.option("--model", default=None)
@click.option("--tree", is_flag=True, help="nest children under their parent (indented). A child whose parent is filtered out of this listing shows at top level.")
@click.option("--open", "open_", is_flag=True, help="only open tickets (everything but done and in_prod; on_staging counts as open, it is waiting for prod). Shortcut for the common view; ignored if --status is given.")
@click.option("--all", "show_all", is_flag=True, help="print every match. Without it a terminal (or an agent's shell) gets 50, open tickets first; output piped to another program is always complete.")
def list_cmd(status, type_, priority, parent, blocked_by, blocked_on, project, team, assignee, model, tree, open_, show_all):
    """List tickets, optionally filtered. Most urgent first."""
    parent_id = resolve_tid(parent) if parent else None
    blocked_by_id = resolve_tid(blocked_by) if blocked_by else None
    rows = tixdb.list_tickets(status, type_, priority, parent_id, project, team, assignee, model, blocked_by_id, blocked_on)
    if blocked_on == "":  # TI-120: --blocked-on '' = blocked tickets still missing a reason
        rows = [t for t in rows if t["status"] == "blocked" and not (t.get("blocked_on") or "").strip()]
        click.echo(f"{len(rows)} blocked ticket(s) with no --blocked-on", err=True)
    if open_ and not status:
        rows = [t for t in rows if t["status"] not in tixdb.CLOSED_STATUSES]
    if not rows:
        click.echo("no tickets")
        return
    limit = _row_limit(show_all, parsed_by_scripts=True)
    shown = _keep(rows, limit)
    for line in ([fmt_row(t) for t in shown] if not tree else _tree_lines(shown)):
        click.echo(line)
    _echo_more(len(rows), limit, "`tix list --all` with the same filters, or narrow them (--open, --project, --assignee)")


def _tree_lines(rows):
    in_listing = {t["id"] for t in rows}
    children: dict = {}
    roots = []
    for t in rows:
        if t["parent_id"] in in_listing:
            children.setdefault(t["parent_id"], []).append(t)
        else:
            roots.append(t)
    lines, done = [], set()

    def emit(t, depth):
        if t["id"] in done:
            return
        done.add(t["id"])
        lines.append(("    " * (depth - 1) + "  └─ " if depth else "") + fmt_row(t))
        for c in children.get(t["id"], []):
            emit(c, depth + 1)

    # rows after roots: tickets in a parent loop (possible in older data) have no root, so without
    # this they would not be printed at all
    for t in roots + rows:
        emit(t, 0)
    return lines


@cli.group()
def project():
    """Register and list projects. A project must be registered before tickets can use it.

    A project is a multi-month or permanent initiative, not a single piece of work. If it'll be
    done in weeks, that's an epic inside a project."""


@project.command("add")
@click.argument("name")
@click.option("--key", default=None, help="2-letter code for ticket numbers, e.g. NS. Auto-derived if omitted.")
@click.option("--folder", required=True,
              help="required — absolute path where this project's context/files/downloads live. "
                   "Created if missing. Not just for codebases — every project gets one.")
def project_add(name, key, folder):
    row = die_on_tix_error(tixdb.add_project, name, folder, key)
    verb = {"created": "registered", "updated": "updated", "unchanged": "already registered"}[row.get("_state", "created")]
    click.echo(f"{verb} project '{row['name']}' — key {row['key']} (tickets will be {row['key']}-1, {row['key']}-2, ...), folder {row.get('folder', folder)}")


@project.command("list")
def project_list():
    rows = tixdb.list_projects_registry()
    if not rows:
        click.echo("no projects registered yet — tix project add \"name\" --folder /path")
        return
    for r in rows:
        folder = f" -> {r['folder']}" if r.get("folder") else ""
        if r.get("folder") and not os.path.isdir(r["folder"]):
            folder += "  (MISSING -- tix project set-folder)"
        click.echo(f"{r['key']:<4} {r['name']:<24} {r['ticket_count']} ticket(s){folder}")


@project.command("rename")
@click.argument("identifier")
@click.argument("new_name")
def project_rename(identifier, new_name):
    """Rename a project's display name (by its current key or name). The key never
    changes — ticket ids like AG-6 stay valid everywhere they're already referenced."""
    row = die_on_tix_error(tixdb.rename_project, identifier, new_name)
    click.echo(f"renamed {row['key']} to '{row['name']}' — key unchanged, existing tickets updated")


@project.command("set-folder")
@click.argument("identifier")
@click.argument("folder")
@click.option("--no-create", is_flag=True, help="don't create the folder if it doesn't exist")
def project_set_folder(identifier, folder, no_create):
    """Point a project at a new folder (by key or name) -- for when its directory moved or
    was renamed. Key and tickets are untouched. FOLDER must be an absolute path; it is
    created if missing unless --no-create."""
    row = die_on_tix_error(tixdb.set_project_folder, identifier, folder, not no_create)
    click.echo(f"project {row['key']} ('{row['name']}') folder: {row['old_folder'] or '(none)'} -> {row['folder']}")


@cli.command()
def projects():
    """Shortcut for `tix project list`."""
    project_list.callback()


@cli.group()
def team():
    """Register and list teams. A team must be registered before tickets can use it."""


@team.command("add")
@click.argument("name")
def team_add(name):
    row = die_on_tix_error(tixdb.add_team, name)
    click.echo(f"registered team '{row['name']}'")


@team.command("list")
def team_list():
    rows = tixdb.list_teams_registry()
    if not rows:
        click.echo("no teams registered yet — tix team add \"name\"")
        return
    for r in rows:
        click.echo(f"{r['name']:<16} {r['ticket_count']} ticket(s)")


@cli.command()
def teams():
    """Shortcut for `tix team list`."""
    team_list.callback()


@cli.command()
@click.argument("tid")
@click.option("--deleted", is_flag=True, help="print the kept record of a deleted ticket: who deleted it and when, the ticket, its notes and its history")
def show(tid, deleted):
    """Show full detail for one ticket (by ticket key or id), including its notes."""
    if deleted:
        _show_deleted(tid)
        return
    real_id = resolve_tid(tid)
    _echo_ticket(tixdb.get_ticket(real_id), tixdb.list_notes(real_id))


def _show_deleted(tid):
    gone = tixdb.get_deleted(tid)
    if not gone:
        click.echo(f"no deleted ticket '{tid}' (tix rm --list shows them all)", err=True)
        raise SystemExit(1)
    click.echo(f"DELETED by {gone['deleted_by']} on {fmt_ts(gone['deleted_at'])}\n")
    record = gone["record"]
    _echo_ticket(record["ticket"], record["notes"])
    if record["events"]:
        click.echo("\nhistory:")
        for e in record["events"]:
            who = f" ({e['author']})" if e["author"] else ""
            what = "created" if e["field"] == "created" else f"{e['field']}: {e['old_value']} -> {e['new_value']}"
            click.echo(f"  [{fmt_ts(e['created_at'])}]{who} {what}")


def _echo_ticket(t, notes):
    for k, v in t.items():
        if k in ("created_at", "updated_at"):
            v = fmt_ts(v)
        click.echo(f"{k}: {v}")
    if notes:
        click.echo("\nnotes:")
        for n in notes:
            who = f" ({n['author']})" if n["author"] else ""
            mark = _decision_tag(n) + " " if n.get("kind") == "decision" else ""
            click.echo(f"  [{fmt_ts(n['created_at'])}]{who} {mark}{n['text']}")


def _decision_tag(n):
    bits = ["DECISION"]
    if n.get("decided_by"):
        bits.append(f"by {n['decided_by']}")
    if n.get("channel"):
        bits.append(f"via {n['channel']}")
    return "[" + " ".join(bits) + "]"


@cli.group()
def note():
    """Append-only work-log entries on a ticket. Description stays the current summary;
    notes are the running history of what actually happened."""


# ignore_unknown_options: a note body that merely CONTAINS or STARTS with "--flag" text (quoted
# CLI options, say) must be taken as the positional TEXT, not rejected as an unknown option
# (TI-91). A lone mistyped option (one token, no whitespace) is still caught below.
@note.command("add", context_settings={"ignore_unknown_options": True})
@click.argument("tid")
@click.argument("text")
@click.option("--author", default=None, help="defaults to $TIX_AGENT if set")
@click.option("--created-at", default=None, help="backdate the note's timestamp (ISO date or datetime, e.g. 2026-08-15) — for importing history, not normal use")
@click.option("--decision", "decision", is_flag=True, help="record this note as a DECISION: the verbatim words someone decided with (needs --by). Listed by `tix decisions`.")
@click.option("--by", "decided_by", default=None, help="with --decision: who decided (e.g. Alice)")
@click.option("--channel", default=None, help="with --decision: where it was said, e.g. chat:12345 (channel:message-id)")
def note_add(tid, text, author, created_at, decision, decided_by, channel):
    """Add a note. This is how you FINISH a ticket: before `tix update <KEY> --status done`,
    write down, for someone with none of your context:

    \b
    1. What you actually did (not just what the ticket asked for).
    2. Where the output is: absolute paths, commit hashes, ticket keys, service names.
    3. What you found: the finding, the constraint, the dead end. Most useful, most skipped.
    4. What you did NOT do, and why.
    5. Open questions you couldn't decide alone.

    Say plainly if something failed, was skipped, or is unverified.

    Shell-safe for long or code-heavy notes: pass TEXT as '-' and the note is read from
    stdin. With a QUOTED heredoc delimiter the shell expands nothing, so backticks, $VARS,
    $(...) and quotes arrive exactly as typed:

    \b
      tix note add TI-1 - <<'EOF'
      Ran `git log`, cost $5, see "quoted" bits -- all stored verbatim.
      EOF

    (In double quotes the shell would run `git log` and expand $5 before tix saw them.)

    Decisions (so they don't get buried in long notes and re-asked): add --decision with
    --by and optionally --channel; TEXT is the decider's VERBATIM words.

    \b
      tix note add TI-1 "1 Same rule" --decision --by Alice --channel chat:4821

    List them with `tix decisions`."""
    if text == "-":
        text = sys.stdin.read().rstrip("\n")
    if text.startswith("-") and not any(c.isspace() for c in text):
        click.echo(f"'{text}' looks like a mistyped option, not a note -- nothing added. "
                    "A real note is a sentence; put the text in quotes.", err=True)
        raise SystemExit(2)
    if not text.strip():
        click.echo("note text is empty -- nothing added", err=True)
        raise SystemExit(1)
    real_id = resolve_tid(tid)
    author = resolve_by(author)
    if not author:
        click.echo("--author is required (or set $TIX_AGENT) -- a note with no author is unreadable history", err=True)
        raise SystemExit(1)
    created_at = parse_created_at(created_at)
    if (decided_by or channel) and not decision:
        click.echo("--by/--channel only apply with --decision -- nothing added", err=True)
        raise SystemExit(1)
    if decision and not (decided_by or "").strip():
        click.echo("--decision needs --by NAME (who decided) -- nothing added", err=True)
        raise SystemExit(1)
    if decision:
        die_on_tix_error(tixdb.add_note, real_id, text, author, created_at,
                         "decision", decided_by.strip(), (channel or "").strip())
        click.echo("decision added")
        return
    die_on_tix_error(tixdb.add_note, real_id, text, author, created_at)
    click.echo("note added")


@note.command("list")
@click.argument("tid")
def note_list(tid):
    real_id = resolve_tid(tid)
    notes = tixdb.list_notes(real_id)
    if not notes:
        click.echo("no notes")
        return
    for n in notes:
        who = f" ({n['author']})" if n["author"] else ""
        mark = _decision_tag(n) + " " if n.get("kind") == "decision" else ""
        click.echo(f"[{fmt_ts(n['created_at'])}]{who} {mark}{n['text']}")


@cli.command()
@click.option("--project", default=None, help="only decisions on tickets in this project (name or key)")
@click.option("--search", default=None, help="case-insensitive substring match on the verbatim text")
def decisions(project, search):
    """List recorded decisions (notes added with `tix note add --decision`), newest first:
    date, ticket, who decided, channel, and the verbatim words. Check here before asking
    for a decision that may already have been made."""
    rows = tixdb.list_decisions(project=project, search=search)
    if not rows:
        click.echo("no decisions")
        return
    for r in rows:
        click.echo(f"[{fmt_ts(r['created_at'])}] {r['ticket_key']:<8} {r['decided_by'] or '-'} "
                   f"({r['channel'] or '-'}): {r['text']}")


@cli.command()
@click.argument("tid")
@click.option("--title", default=None)
@click.option("--desc", default=None, help="REPLACES the whole description (use --append-desc to add to it). '-' reads it from stdin.")
@click.option("--append-desc", "append_desc", default=None, help="append to the existing description (blank line between), instead of replacing it. Pass '-' to read the text from stdin.")
@click.option("--status", default=None, type=click.Choice(tixdb.STATUSES))
@click.option("--priority", default=None, type=click.Choice(tixdb.PRIORITIES))
@click.option("--type", "type_", default=None, type=click.Choice(tixdb.TYPES))
@click.option("--parent", default=None, help="parent ticket key or id, usually an epic. Pass \"\" to clear.")
@click.option("--blocked-by", "blocked_by", default=None, help="ticket key or id this is stuck behind. Pass \"\" to clear.")
@click.option("--blocked-on", "blocked_on", default=None, help="person (alice) or ticket key (NS-3) this waits on. Pass \"\" to clear.")
@click.option("--project", default=None)
@click.option("--team", default=None)
@click.option("--assignee", default=None)
@click.option("--model", default=None)
@click.option("--tags", default=None)
@click.option("--staging-sha", "staging_sha", default=None, help="commit id (7-40 hex) live on staging. Pass \"\" to clear.")
@click.option("--prod-sha", "prod_sha", default=None, help="commit id (7-40 hex) live in production. Pass \"\" to clear.")
@click.option("--no-note-reason", "no_note_reason", default=None, help="escape hatch for closing (done/in_prod) a ticket that has no notes: why. Logged as a note on the ticket.")
@click.option("--by", default=None, help="who's making this change — defaults to $TIX_AGENT if set. Used to skip your own entries in your inbox, nothing else.")
def update(tid, title, desc, append_desc, status, priority, type_, parent, blocked_by, blocked_on, project, team, assignee, model, tags, staging_sha, prod_sha, no_note_reason, by):
    """Update fields on a ticket (by ticket key or id)."""
    real_id = resolve_tid(tid)
    fields = {}
    if title is not None:
        fields["title"] = title
    if desc is not None and append_desc is not None:
        click.echo("--desc and --append-desc are mutually exclusive", err=True)
        raise SystemExit(1)
    if desc is not None:
        fields["description"] = _dash_is_stdin(desc, "--desc")
    if append_desc is not None:
        append_desc = _dash_is_stdin(append_desc, "--append-desc")
        if not append_desc.strip():
            click.echo("--append-desc text is empty -- nothing changed", err=True)
            raise SystemExit(1)
    if status is not None:
        fields["status"] = status
    if priority is not None:
        fields["priority"] = priority
    if type_ is not None:
        fields["type"] = type_
    if parent is not None:
        fields["parent_id"] = resolve_tid(parent) if parent else None
    if blocked_by is not None:
        fields["blocked_by"] = resolve_tid(blocked_by) if blocked_by else None
    if blocked_on is not None:
        fields["blocked_on"] = blocked_on
    if project is not None:
        fields["project"] = project
    if team is not None:
        fields["team"] = team
    if assignee is not None:
        fields["assignee"] = assignee
    if model is not None:
        fields["model"] = model
    if tags is not None:
        fields["tags"] = tags
    if staging_sha is not None:
        fields["staging_sha"] = staging_sha
    if prod_sha is not None:
        fields["prod_sha"] = prod_sha
    if not fields and append_desc is None:
        click.echo("nothing to update", err=True)
        raise SystemExit(1)
    by = resolve_by(by)
    t = die_on_tix_error(tixdb.update_ticket, real_id, by, append_desc=append_desc, no_note_reason=no_note_reason, **fields)
    if model is not None:  # TI-122
        _warn_opus_short(model, t["description"])
    click.echo(f"updated {t['ticket_key'] or ('#' + str(real_id))}")


@cli.command()
@click.argument("tid", required=False)
@click.option("--by", default=None, help="who is deleting it: required, defaults to $TIX_AGENT")
@click.option("--list", "list_", is_flag=True, help="list deleted tickets instead: when, which, by whom")
@click.option("--all", "show_all", is_flag=True, help="with --list: print every one, not just 50")
def rm(tid, by, list_, show_all):
    """Delete a ticket (by ticket key or id). Refused while it still has child tickets, or
    while other tickets are marked as blocked by it.

    A full record is kept: `tix rm --list` shows what was deleted, `tix show --deleted <KEY>` prints
    one with its notes and history. The key is never used again."""
    if list_ == bool(tid):
        raise click.UsageError("give a ticket to delete, or --list")
    if list_:
        rows = tixdb.list_deleted()
        limit = _row_limit(show_all)
        for r in rows[:limit]:
            click.echo(f"[{fmt_ts(r['deleted_at'])}] {r['ticket_key'] or '#' + str(r['ticket_id']):<8} "
                       f"deleted by {r['deleted_by']}: {r['title']}")
        if not rows:
            click.echo("no deleted tickets")
        _echo_more(len(rows), limit, "`tix rm --list --all`")
        return
    by = resolve_by(by).strip()
    if not by:
        click.echo("--by is required (or set $TIX_AGENT) -- the record must say who deleted it. Nothing deleted.", err=True)
        raise SystemExit(1)
    real_id = resolve_tid(tid)
    key = tixdb.get_ticket(real_id)["ticket_key"] or f"#{real_id}"
    die_on_tix_error(tixdb.delete_ticket, real_id, by)
    click.echo(f"deleted {key} (record kept: tix show --deleted {key.lstrip('#')})")


@cli.command()
@click.argument("text")
@click.option("--all", "show_all", is_flag=True, help="print every match, not just 50")
def search(text, show_all):
    """Full-text search across title, description, tags, project, team, assignee, key, and notes.
    Every word must appear somewhere on the ticket, in any order; case doesn't matter. For an
    exact phrase, put double quotes inside the argument: tix search '"vendor refund"'.
    Prints a short description preview under each match, since the match may be in the
    description or a note rather than the title -- run `tix show <key>` to read the rest.
    Prints 50 matches, open tickets first, and says how many more there are."""
    rows = tixdb.search_tickets(text)
    if not rows:
        click.echo("no matches")
        return
    limit = _row_limit(show_all)
    for t in _keep(rows, limit):
        click.echo(fmt_row(t))
        snippet = fmt_snippet(t.get("description"))
        if snippet:
            click.echo(f"         {snippet}")
    _echo_more(len(rows), limit, "`tix search --all` with the same words, or add a word to narrow it")


def _story_check(desc):
    """A story's description is 'incomplete' if it has no Acceptance Criteria
    section, or that section is still the unfilled Given/[context]/[action]/
    [outcome] placeholder from the template -- a warning signal only, never a
    reason to refuse anything. Scoped to --type story specifically, not every
    ticket -- a task or bug was never asked to look like a user story."""
    problems = []
    m = re.search(r"^##\s+Acceptance Criteria\s*$", desc or "", re.MULTILINE)
    if not m:
        problems.append("no 'Acceptance Criteria' section")
        return problems
    rest = desc[m.end():]
    next_header = re.search(r"^##\s+", rest, re.MULTILINE)
    content = (rest[:next_header.start()] if next_header else rest).strip()
    if not content or "[context]" in content or "[action]" in content or "[outcome]" in content:
        problems.append("Acceptance Criteria section is still the unfilled template")
    return problems


@cli.command()
@click.argument("tid")
def check(tid):
    """Warn if a --type story ticket is missing real Acceptance Criteria.
    Never blocks -- a warning signal, same as tix guard check's philosophy.
    No-op (prints nothing, exits 0) for any type other than story."""
    real_id = resolve_tid(tid)
    t = tixdb.get_ticket(real_id)
    if t["type"] != "story":
        click.echo(f"'{t['type']}' tickets aren't checked -- this only applies to --type story")
        return
    problems = _story_check(t.get("description"))
    if not problems:
        click.echo("looks complete -- has real Acceptance Criteria")
        return
    click.echo(f"{len(problems)} issue(s):")
    for p in problems:
        click.echo(f"  - {p}")


@cli.command()
@click.option("--limit", default=20, help="how many entries to show")
@click.option("--project", default=None)
@click.option("--team", default=None)
@click.option("--status", default=None, type=click.Choice(tixdb.STATUSES))
@click.option("--type", "type_", default=None, type=click.Choice(tixdb.TYPES))
@click.option("--priority", default=None, type=click.Choice(tixdb.PRIORITIES))
@click.option("--assignee", default=None)
@click.option("--model", default=None)
def activity(limit, project, team, status, type_, priority, assignee, model):
    """Recent history across all tickets — new tickets and notes, newest first.
    Filters combine like a WHERE clause, same as `list`: tix activity --project tix --status in_progress"""
    rows = tixdb.recent_activity(limit, project, team, status, type_, priority, assignee, model)
    if not rows:
        click.echo("no activity yet")
        return
    for r in rows:
        tag = "created" if r["kind"] == "created" else "note"
        who = f" ({r['author']})" if r["author"] else ""
        click.echo(f"[{fmt_ts(r['ts'])}] {r['ticket_key']:<8} {tag:<7}{who} {r['text']}")


@cli.command()
@click.argument("assignee", required=False, default=None)
@click.option("--peek", is_flag=True, help="look without consuming: same set as plain `tix inbox`, but nothing is marked seen and the DB is opened read-only. Prints a count line plus ticket keys.")
@click.option("--since", "since", type=int, default=None, metavar="ID", help="with --peek: only NOTES with id > ID (can only narrow the set, never go past your own seen-watermark)")
@click.option("--all", "show_all", is_flag=True, help="print everything unread, with notes in full (plain `tix inbox` shows the 50 oldest and shortens long notes)")
@click.option("--json", "as_json", is_flag=True, help="with --peek: machine-readable output (note id, ticket key, author, ticket assignee, mentioned, created_at)")
def inbox(assignee, peek, since, show_all, as_json):
    """What changed on your tickets since you last checked — field updates and notes on
    tickets assigned to you, plus any note anywhere that @mentions you by name (e.g.
    "@alice check this"), all authored by someone else. Reading this marks it seen
    (doesn't delete anything; the ticket's own history is unaffected).

    Shows the 50 oldest unread items and says how many are left; those stay unread, so run it
    again for the next 50, or use --all. A changed description is reported by size only: `tix
    show <KEY>` has the text.

    ASSIGNEE defaults to $TIX_AGENT if omitted. Other tix commands print a one-line
    nudge to stderr when your inbox is non-empty (set $TIX_AGENT for that to work) -- only on an
    interactive terminal, and only when the count changed or 5 minutes passed. Piped/captured
    output stays quiet; TIX_INBOX_NUDGE=1 forces it on every command, =0 turns it off.

    --peek [--since ID] [--json] returns the same set WITHOUT marking anything seen (for
    pingers/monitors that must not consume an agent's inbox). Plain peek prints
    "N unread" then the distinct ticket keys; --json prints
    {"assignee","count","max_note_id","items":[{kind,id,ticket_key,author,ticket_assignee,
    mentioned,created_at,...}]}. --since ID keeps only notes with id > ID."""
    who = assignee or os.environ.get("TIX_AGENT", "")
    if not who:
        click.echo("no assignee given and $TIX_AGENT is not set — tix inbox <assignee>", err=True)
        raise SystemExit(1)
    if (since is not None or as_json) and not peek:
        click.echo("--since and --json only work with --peek", err=True)
        raise SystemExit(2)
    if peek:
        items = tixdb.get_inbox(who, readonly=True, since_note_id=since)
        if as_json:
            out = []
            for it in items:
                d = {"kind": it["kind"], "id": it["row_id"], "ticket_key": it["ticket_key"],
                     "author": it["author"], "ticket_assignee": it["ticket_assignee"],
                     "mentioned": bool(it.get("mentioned")), "created_at": it["ts"]}
                if it["kind"] == "event":
                    d.update(field=it["field"], old_value=it["old_value"], new_value=it["new_value"])
                out.append(d)
            max_note = max([d["id"] for d in out if d["kind"] == "note"], default=0)
            click.echo(json.dumps({"assignee": who, "count": len(out), "max_note_id": max_note, "items": out}))
            return
        keys = list(dict.fromkeys(it["ticket_key"] for it in items))
        click.echo(f"{len(items)} unread" + (f" on {len(keys)} ticket(s)" if items else ""))
        if keys:
            click.echo(" ".join(keys))
        return
    upto = tixdb.latest_ids()
    items = tixdb.get_inbox(who, upto=upto)
    if not items:
        click.echo("inbox empty")
        tixdb.mark_inbox_seen(who, upto)
        return
    limit = _row_limit(show_all)
    for it in items[:limit]:
        who_did = f" ({it['author']})" if it["author"] else ""
        text = it["text"] if show_all else _clip(it["text"] or "", NOTE_PREVIEW_CHARS)
        if it["kind"] == "event" and it["field"] == "created" and (it["ticket_assignee"] or "").lower() != who.strip().lower():
            click.echo(f"[{fmt_ts(it['ts'])}] {it['ticket_key']:<8} new child of {it['parent_key']}{who_did} (watched) — {it['title']}")
        elif it["kind"] == "event" and it["field"] == "created":
            click.echo(f"[{fmt_ts(it['ts'])}] {it['ticket_key']:<8} created, assigned to you{who_did} — {it['title']}")
        elif it["kind"] == "event" and it["field"] == "assignee" and (it["new_value"] or "").lower() == who.strip().lower():
            click.echo(f"[{fmt_ts(it['ts'])}] {it['ticket_key']:<8} assigned to you{who_did} — {it['title']}")
        elif it["kind"] == "event" and it["field"] == "description":
            delta = len(it["new_value"] or "") - len(it["old_value"] or "")
            size = f"{delta:+d} chars" if delta else "same length"
            click.echo(f"[{fmt_ts(it['ts'])}] {it['ticket_key']:<8} description changed{who_did} ({size})")
        elif it["kind"] == "event":
            click.echo(f"[{fmt_ts(it['ts'])}] {it['ticket_key']:<8} {it['field']} changed{who_did}: {it['old_value']} -> {it['new_value']}")
        elif it.get("mentioned"):
            click.echo(f"[{fmt_ts(it['ts'])}] {it['ticket_key']:<8} @mention{who_did}: {text}")
        else:
            click.echo(f"[{fmt_ts(it['ts'])}] {it['ticket_key']:<8} note{who_did}: {text}")
    left = items[limit:] if limit is not None else []
    _echo_more(len(items), limit, "`tix inbox` again for the next ones, or `tix inbox --all`")
    tixdb.mark_inbox_seen(who, upto, left)


@cli.command()
@click.option("--parent", "parent", default=None, help="ticket (usually an epic) whose new children you want in your inbox")
@click.option("--stop", is_flag=True, help="with --parent: stop watching it")
@click.option("--as", "who", default=None, help="watcher name -- defaults to $TIX_AGENT")
def watch(parent, stop, who):
    """Watch an epic: new tickets created under it show up in `tix inbox` (and the
    'N ticket(s) changed' nudge). With no --parent, lists what you are watching.
    Children created since your last `tix inbox` are included on the first read."""
    who = who or os.environ.get("TIX_AGENT", "")
    if not who:
        click.echo("no watcher given and $TIX_AGENT is not set -- tix watch --as <name>", err=True)
        raise SystemExit(1)
    if not parent:
        rows = tixdb.list_watches(who)
        if not rows:
            click.echo("not watching anything")
        for r in rows:
            click.echo(f"{r['ticket_key']:<8} {r['title']}")
        return
    real_id = resolve_tid(parent)
    if stop:
        click.echo("unwatched" if tixdb.unwatch_ticket(who, real_id) else "was not watching that ticket")
        return
    tixdb.watch_ticket(who, real_id)
    click.echo(f"watching {parent} -- new children will appear in tix inbox")


# Generic "did real work happen" heuristics, in case no role-conf is given or readable.
# git's own options may sit before the subcommand: git -C dir commit, git -c a=b push.
_GIT_OPTIONS = r"""(?:-[Cc]\s+(?:"[^"]*"|'[^']*'|\S+)\s+|--?[\w-]+(?:=(?:"[^"]*"|'[^']*'|\S+))?\s+)*"""
DEFAULT_WORK_PATTERNS = [
    rf"\bgit\s+{_GIT_OPTIONS}(commit|push|merge|reset|checkout)\b",
    r"\bsystemctl\s+(?!.*(status|is-active|list|show|cat))",
    r"\bdocker\s+(run|rm|stop|start|restart|exec|build|compose)\b",
    r"\bapt(-get)?\s+(install|remove|purge)\b",
    r"\b(rm|mv|chmod|chown|tee|crontab)\s",
]
# Claude Code records file edits as tool calls, not shell commands.
CLAUDE_CODE_EXTRA_PATTERNS = [r'"name":"(Edit|Write|MultiEdit|NotebookEdit)"']
# For --format lines, which has no structure to go by.
TIX_ACTIVITY_PATTERN = r'(^|[^a-zA-Z])tix\s+(add|update|note)(\s|"|$)'
# What a tix command that changed something prints.
TIX_CONFIRMATION = r"(?m)^(created \S+-\d+|updated \S+|(note|decision) added)\s*$"

# Words that may stand before the command that actually runs.
_SHELLS = ("bash", "sh", "zsh", "dash")
_SHELL_KEYWORDS = {"do", "then", "else", "elif", "if", "while", "until", "!", "{", "time"}
# Commands that run another command, with those of their options that take a value.
_WRAPPERS = {"sudo": "ughpCDRT", "env": "uC", "nohup": "", "command": "", "exec": "a", "xargs": "IndLPsaE",
             "nice": "n", "timeout": "ks", "setsid": "", "stdbuf": "ioe"}


def _simple_commands(text, depth=0):
    """Split shell text into its simple commands, each a list of words without quotes. Good enough to
    tell what runs from what is only mentioned: quoted text, comments and heredoc bodies are not
    commands; $(...), backticks, sudo/env/xargs and text handed to a shell are looked into."""
    commands, words, word, quote, stack, heredocs, i = [], [], None, "", [], [], 0

    def end_word():
        nonlocal word
        if word is not None:
            words.append(word)
            word = None

    def end_command():
        nonlocal words
        end_word()
        if words:
            commands.append(words)
        words = []

    while i < len(text):
        c, two = text[i], text[i:i + 2]
        if quote == "'":
            if c == "'":
                quote = ""
            else:
                word += c
        elif c == "\\":
            if text[i + 1:i + 2] != "\n":
                word = (word or "") + text[i + 1:i + 2]
            i += 1
        elif two == "$(" or (c == "`" and not (stack and stack[-1][0] == "`")):
            stack.append((c, words, word, quote))
            words, word, quote = [], None, ""
            i += two == "$("
        elif stack and not quote and c == {"$": ")", "`": "`", "(": ")"}[stack[-1][0]]:
            end_command()
            opener, words, word, quote = stack.pop()
            if opener != "(":
                word = (word or "") + "$()"
        elif quote:
            if c == '"':
                quote = ""
            else:
                word += c
        elif c in "'\"":
            quote, word = c, word or ""
        elif c == "(":
            end_command()
            stack.append((c, [], None, ""))
        elif two == "<<" and text[i:i + 3] != "<<<":
            m = re.match(r"<<(-?)\s*(['\"]?)([^\s'\"<>|&;()]+)\2", text[i:])
            end_word()
            if m:
                heredocs.append((m[3].lstrip("\\"), bool(m[1]), words))
                i += m.end() - 1
            else:
                i += 1
        elif c == "\n":
            end_command()
            for mark, tabs, reader in heredocs:
                body = []
                while i + 1 < len(text):
                    end = text.find("\n", i + 1)
                    end = len(text) if end < 0 else end
                    line, i = text[i + 1:end], end
                    if (line.lstrip("\t") if tabs else line) == mark:
                        break
                    body.append(line)
                if any(w.rsplit("/", 1)[-1] in (*_SHELLS, "ssh") for w in reader):
                    commands.append(["bash", "-c", "\n".join(body)])
            heredocs = []
        elif c in ";|" or (c == "&" and text[i - 1:i] not in ("<", ">") and text[i + 1:i + 2] != ">"):
            end_command()
        elif c.isspace():
            end_word()
        elif c == "#" and word is None:
            end = text.find("\n", i)
            i = (len(text) if end < 0 else end) - 1
        else:
            word = (word or "") + c
        i += 1
    end_command()
    for _, outer, last, _ in reversed(stack):  # unbalanced: keep what was collected
        words, word = outer, last
        end_command()

    result = []
    for words in commands:
        result += _unwrap(words, depth)
    return result


def _unwrap(words, depth):
    """Strip what stands before the real command; look into the text given to bash -c, eval and ssh."""
    def skip_options(words, with_value):
        while words and words[0].startswith("-") and words[0] != "-":
            takes_value = len(words[0]) == 2 and words[0][1] in with_value
            words = words[1 + takes_value:]
        return words

    while words:
        name = words[0].rsplit("/", 1)[-1]
        if name in _SHELL_KEYWORDS or re.match(r"\w+\+?=", words[0]):
            words = words[1:]
        elif name in _WRAPPERS:
            words = skip_options(words[1:], _WRAPPERS[name])
            if name == "timeout":
                words = words[1:]
        else:
            break
    if not words:
        return []
    inner = None
    if name in _SHELLS:
        for i, w in enumerate(words[1:-1], 1):
            if re.fullmatch(r"-[a-z]*c", w):
                inner = words[i + 1]
                break
    elif name == "eval":
        inner = " ".join(words[1:])
    elif name == "ssh":
        inner = " ".join(skip_options(words[1:], "bcDEeFIiJLlmOopQRSWw")[1:])
    if inner and depth < 5:
        return _simple_commands(inner, depth + 1)
    return [[name, *words[1:]]]


def _parse_transcript(window):
    """(tool calls with their results, whether every line could be read) from Claude Code JSONL. Only the
    assistant's tool_use blocks and the tool_result blocks answering them count: chat text, file contents
    and the transcript's own bookkeeping records do not."""
    calls, results, clean = [], {}, True
    for line in window.split("\n"):
        if not line.strip():
            continue
        try:
            entry = json.loads(line)
            kind = entry.get("type")
            blocks = (entry.get("message") or {}).get("content") if kind in ("assistant", "user") else None
            for b in blocks if isinstance(blocks, list) else ():
                if kind == "assistant" and b.get("type") == "tool_use":
                    calls.append((b["id"], b["name"], b["input"]))
                elif kind == "user" and b.get("type") == "tool_result":
                    content = b.get("content")
                    if isinstance(content, list):
                        content = "\n".join(c.get("text") or "" for c in content)
                    results[b["tool_use_id"]] = (bool(b.get("is_error")), content or "")
        except (ValueError, KeyError, TypeError, AttributeError):
            clean = False
    return [(name, args, results.get(id_)) for id_, name, args in calls], clean


def _is_tix_write(words):
    return words[0] == "tix" and (words[1:2] in (["add"], ["update"]) or words[1:3] == ["note", "add"])


def _recorded_in_tix(commands, args, result):
    """Did this shell call change a ticket? tix confirms every change, so the confirmation settles it.
    Without one, a call that failed did not; a call that succeeded did only if its output went
    somewhere the transcript doesn't show."""
    if not any(_is_tix_write(w) for w in commands):
        return False
    if result is None:
        return True  # no result recorded (yet): give the benefit of the doubt
    is_error, output = result
    if re.search(TIX_CONFIRMATION, output):
        return True
    if is_error:
        return False
    # quoted text, 2>&1, || and "| tail" leave the output in view; any other pipe, > or $(...) may hide it
    rest = re.sub(r"""'[^']*'|"[^"$`]*"|2>&1|\|\||\|\s*(tail|head|cat|tee)\b""", "", args["command"])
    return bool(args.get("run_in_background") or "<persisted-output>" in output or re.search(r"[>|`]|\$\(", rest))


def _did_work(name, args, commands, result, patterns, custom):
    """Did this tool call change something? Built-in patterns look at the commands that ran, a role-conf's
    own patterns at the whole command text, and both at the tool's name for anything but the shell."""
    if result is None:
        return False
    is_error, output = result
    if name != "Bash":
        # values with spaces are prose (a message, a prompt); ids and names are what a pattern can mean
        args = {k: v for k, v in args.items() if not (isinstance(v, str) and re.search(r"\s", v))}
        call = json.dumps({"name": name, "input": args if name.startswith("mcp__") else {}},
                          separators=(",", ":"), ensure_ascii=False)
        return not is_error and any(re.search(p, call) for p in patterns + custom)
    # A failed call did nothing, unless it ran several commands: the earlier ones may have worked.
    if is_error and not (len(commands) > 1 and output.startswith("Exit code")):
        return False
    lines = [" ".join(w if re.fullmatch(r"[^\s'\"]+", w) else shlex.quote(w) for w in words) + " " for words in commands]
    return (any(re.match(p, line) for p in patterns for line in lines)
            or any(re.search(p, args.get("command") or "") for p in custom))


def _guard_checkpoint_path(session):
    if not session:
        return None
    d = Path.home() / ".tix" / "guard-checkpoints"
    d.mkdir(parents=True, exist_ok=True)
    name = re.sub(r"[^A-Za-z0-9_-]", "_", session)[:100]
    if name != session:  # keep two odd ids apart
        name += "-" + hashlib.sha256(session.encode(errors="replace")).hexdigest()[:12]
    return str(d / f"{name}.offset")


def _guard_load_patterns(conf_path, fmt, conf_only=False):
    """(built-in patterns that are active, patterns from the conf).

    A role-conf EXTENDS the generic defaults by default -- a conf naturally reads as
    "the extra things my job does that the defaults miss" (that's how the examples in
    examples/role-confs/ are written), so silently dropping the defaults the moment a
    conf is supplied means a role stops being checked for file edits, rm, git commit
    etc. without any signal that happened. Pass --conf-only for the old full-override
    behaviour, for a role that genuinely wants to declare its own complete rule set.
    Prints what's active to stderr either way, since silence is what made this a bug
    report the first time (TI-59)."""
    patterns = list(DEFAULT_WORK_PATTERNS)
    if fmt == "claude-code":
        patterns = patterns + CLAUDE_CODE_EXTRA_PATTERNS

    if not conf_path:
        return patterns, []

    try:
        lines = Path(conf_path).read_text().splitlines()
        custom = [ln.strip() for ln in lines if ln.strip() and not ln.strip().startswith("#")]
    except Exception:
        custom = []

    if not custom:
        return patterns, []

    if conf_only:
        click.echo(f"guard check: using {len(custom)} pattern(s) from {conf_path}; "
                    "built-in defaults NOT active (--conf-only)", err=True)
        return [], custom

    click.echo(f"guard check: using {len(custom)} pattern(s) from {conf_path} "
                f"plus {len(patterns)} built-in default(s)", err=True)
    return patterns, custom


def _drop_unfinished_line(window, end):
    """Leave a last line that is still being written for the next check."""
    head, newline, last = window.rpartition("\n")
    try:
        json.loads(last or "{}")
    except ValueError:
        return head + newline, end - len(last)
    return window, end


def _guard_check_impl(transcript, fmt, conf, checkpoint, session, conf_only=False):
    ckpt_path = checkpoint or _guard_checkpoint_path(session)
    offset = 0
    if ckpt_path and os.path.exists(ckpt_path):
        try:
            offset = int((Path(ckpt_path).read_text() or "0").strip())
        except Exception:
            offset = 0

    if fmt == "claude-code":
        if not transcript or not os.path.exists(transcript):
            return {"decision": "allow", "reason": None}
        raw = Path(transcript).read_text(errors="ignore")
    else:
        raw = sys.stdin.read()

    if offset > len(raw):
        offset = 0
    window, new_offset = raw[offset:], len(raw)
    if fmt == "claude-code":
        window, new_offset = _drop_unfinished_line(window, new_offset)

    def mark_seen():
        if ckpt_path:
            try:
                Path(ckpt_path).write_text(str(new_offset))
            except Exception:
                pass

    patterns, custom = _guard_load_patterns(conf, fmt, conf_only)
    if fmt == "claude-code":
        calls, clean = _parse_transcript(window)
        calls = [(name, args, _simple_commands(args.get("command") or "") if name == "Bash" else [], result)
                 for name, args, result in calls]
        did_work = any(_did_work(*call, patterns, custom) for call in calls)
        # a line that can't be read may have been the tix call: don't block on half the story
        recorded = not clean or any(_recorded_in_tix(commands, args, result)
                                    for name, args, commands, result in calls if name == "Bash")
    else:
        did_work = any(re.search(p, window) for p in patterns + custom)
        recorded = re.search(TIX_ACTIVITY_PATTERN, window)

    if not did_work or recorded:
        mark_seen()
        return {"decision": "allow", "reason": None}

    return {
        "decision": "block",
        "reason": (
            "Real work happened without any tix activity (no 'tix add' / 'tix update' / "
            "'tix note' run) since the last check. File it if this was a real unit of work, "
            "or proceed if it genuinely didn't need one. If you do file it, pick the type "
            "deliberately: --type bug if something was broken or behaved differently from "
            "what it claims (even if you fixed it in the same breath), task for a unit of "
            "work, story/epic for larger scope -- a bug filed as a note on a task ticket is "
            "invisible to anyone who didn't already know to open it. This checks the window "
            "since the last time it allowed a turn through, not the whole session, so it "
            "won't re-flag the same thing forever once you've either filed it or moved past it."
        ),
    }


@cli.group()
def guard():
    """Enforcement primitives for wiring tix into an agent harness as a hard gate,
    not just a written convention. `guard check` is harness-agnostic on purpose --
    see docs/ENFORCEMENT.md in the repo (github.com/tinytools-cli/tix) for how to wire it
    into your own harness's hook or callback mechanism (a Claude Code Stop-hook
    adapter is included as a worked example)."""


@guard.command("check")
@click.option("--transcript", default=None, help="path to a transcript file. Required when --format is claude-code.")
@click.option("--format", "fmt", default="claude-code", type=click.Choice(["claude-code", "lines"]),
              help="'claude-code' reads the tool calls in a Claude Code session transcript (JSONL) at --transcript. "
                   "'lines' reads plain text from stdin instead -- one action/command per line, for "
                   "any other harness's adapter to produce however it logs its own actions.")
@click.option("--conf", default=None, help="path to a role-conf file, one regex per line ('#' comments allowed). "
                                            "EXTENDS the built-in generic defaults by default -- write a conf as "
                                            "'the extra things my job does that the defaults miss'. Falls back to "
                                            "just the built-in defaults if omitted or unreadable.")
@click.option("--conf-only", is_flag=True, default=False, help="with --conf, use ONLY the conf's patterns -- the "
                                                                 "built-in defaults (including file-edit detection) "
                                                                 "are not active. For a role that wants to declare "
                                                                 "its complete rule set, not just extras.")
@click.option("--checkpoint", default=None, help="checkpoint file path, tracking what's already been reviewed so "
                                                   "the same work isn't re-flagged forever. Auto-derived from "
                                                   "--session under ~/.tix/guard-checkpoints/ if omitted.")
@click.option("--session", default=None, help="session identifier -- only used to derive a default --checkpoint path.")
def guard_check(transcript, fmt, conf, conf_only, checkpoint, session):
    """Decide whether real work happened (per the active generic defaults, extended by
    a role-conf if given) without any tix activity since the last check for this session.

    Prints {"decision": "allow"|"block", "reason": ...} as JSON on stdout and
    always exits 0 -- callers read the JSON, not the exit code, so a caller that
    mishandles this can't get stuck. This command doesn't know or care what's
    calling it or what happens on a block -- that's your harness adapter's job."""
    try:
        result = _guard_check_impl(transcript, fmt, conf, checkpoint, session, conf_only)
    except Exception:
        # Fails open: a broken guard must never be able to wedge a session.
        result = {"decision": "allow", "reason": None}
    click.echo(json.dumps(result))


# TI-124: `tix init` and `tix doctor` -- first-run setup and a read-only health check, so an
# installer can set tix up on a fresh machine and verify it afterwards.
def _slug(text):
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-") or "project"


@cli.command("init")
@click.option("--project", "project_name", default=None, help="register a first project with this name (default: 'General' if no project exists yet)")
@click.option("--key", default=None, help="ticket-number prefix for --project, e.g. GEN. Auto-derived if omitted.")
def init_cmd(project_name, key):
    """Set tix up on a new machine. Safe to run again: a second run changes nothing.

    Creates the database (default ~/.tix/tix.db, or $TIX_DB_PATH) and registers a first
    project. With no --project, registers 'General' (GEN) only if no project exists yet.
    """
    if key and not project_name:
        raise click.UsageError("--key needs --project")
    db_path = Path(tixdb.DB_PATH)
    existed = db_path.exists()
    db_path.parent.mkdir(parents=True, exist_ok=True)
    tixdb.init_db()
    changed = not existed
    projects = tixdb.list_projects_registry()
    if project_name:
        known = {p["name"].lower() for p in projects} | {p["key"].lower() for p in projects}
        want = {project_name.lower()} | ({key.lower()} if key else set())
        if want & known:
            click.echo(f"project '{project_name}' already registered")
        else:
            row = die_on_tix_error(tixdb.add_project, project_name, str(db_path.parent / "projects" / _slug(project_name)), key)
            click.echo(f"registered project '{row['name']}' -- key {row['key']}")
            changed = True
    elif not projects:
        row = die_on_tix_error(tixdb.add_project, "General", str(db_path.parent / "projects" / "general"), "GEN")
        click.echo(f"registered project '{row['name']}' -- key {row['key']}")
        changed = True
    click.echo(f"database: {db_path} ({'created' if not existed else 'already existed'})")
    click.echo(f"tix version: {_tix_version()}")
    click.echo("next: see docs/AGENT_SETUP.md to wire up your agents; run `tix doctor` to verify")
    click.echo(f"web page: answers only to {', '.join(tixdb.web_hosts())}. To open it under another name "
               "(a proxy, a VPN name), start it with TIX_WEB_HOSTS=name[:port][,more]")
    if not changed:
        click.echo("already initialised -- nothing changed")


@cli.command("doctor")
def doctor_cmd():
    """Check that this install works. One OK/FAIL line per check; exit 1 if any FAIL. Read-only."""
    import shutil
    failed = False

    def report(ok, name, detail):
        nonlocal failed
        failed = failed or not ok
        click.echo(f"{'OK  ' if ok else 'FAIL'} {name}: {detail}")

    db_path = Path(tixdb.DB_PATH)
    conn = None
    try:
        conn = tixdb.get_conn_ro()
        conn.execute("SELECT 1 FROM sqlite_master LIMIT 1").fetchone()
        report(True, "database", f"opens read-only ({db_path})")
    except Exception as e:
        hint = " -- run `tix init`" if not db_path.exists() else ""
        report(False, "database", f"cannot open {db_path}: {e}{hint}")
    if conn is not None:
        try:
            have = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            need = {"tickets", "projects", "notes", "ticket_events"}
            if need <= have:
                report(True, "schema", "core tables present")
            else:
                report(False, "schema", f"missing table(s): {', '.join(sorted(need - have))} -- run `tix init`")
        except Exception as e:
            report(False, "schema", str(e))
        conn.close()
    report(True, "version", _tix_version())
    report(True, "web hosts", f"{', '.join(tixdb.web_hosts())} -- as set in this shell; to add a name, set "
                              "TIX_WEB_HOSTS=name[:port][,more] where the web server starts")
    path_tix = shutil.which("tix")
    report(bool(path_tix), "PATH", path_tix or "`tix` not found on PATH")
    raise SystemExit(1 if failed else 0)


if __name__ == "__main__":
    cli()
