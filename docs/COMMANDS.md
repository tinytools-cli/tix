# Command reference

A hand-written overview. `tix --help` and `tix <command> --help` come from the code and win if the two
differ. `ASSIGNEE`, `TID` and so on are positional arguments; everything else is a flag.

## Getting started

- `tix init [--project NAME --key KEY]`: create the database and a first project (`General` / `GEN` unless
  you name one). Safe to run again.
- `tix doctor`: check the database, its tables, the version and `PATH`. Read-only; exits 1 if a check fails.
- `tix --version`.

## Environment

| Variable | Meaning |
|---|---|
| `TIX_AGENT` | your name: default for `--by`, `--author` and `tix inbox` |
| `TIX_DB_PATH` | the database file (default `~/.tix/tix.db`) |
| `TIX_LIMIT` | rows printed by `list`, `search` and `inbox` (default 50; `0` = no limit) |
| `TIX_INBOX_NUDGE` | `1` = print "N ticket(s) changed" on every command, `0` = never |
| `TIX_TZ` | timezone for displayed times (then `TZ`, then UTC) |
| `TIX_NO_UPDATE_CHECK` | `1` = never ask GitHub for the latest version |
| `TIX_WEB_PORT` | port for `tix-web` (default 8791) |

## `tix add TITLE`

Add a new ticket.

| Flag | Notes |
|---|---|
| `--type [epic\|story\|task\|bug\|support]` | epic = weeks-to-a-month of work. story/task/bug/support = hours to a couple of days. |
| `--desc TEXT` | lead with a one-line purpose: `tix search` shows the start of it. `-` reads stdin. |
| `--status [todo\|in_progress\|blocked\|on_staging\|in_prod\|done]` | `on_staging` = built and live on staging, `in_prod` = live in production; `done` is for work that doesn't ship. |
| `--priority [low\|med\|high\|urgent]` | |
| `--parent TEXT` | parent ticket key or id, usually an epic |
| `--blocked-by TEXT` | ticket key or id this is stuck behind — a reference only, not enforced |
| `--blocked-on TEXT` | person or ticket key this waits on (stored case-insensitively; shown as `⏳name` in `list`) |
| `--project TEXT` | **required** — project name or key, must already be registered (`tix project add`) |
| `--team TEXT` | team name — must already be registered (`tix team add`) |
| `--assignee TEXT` | |
| `--model TEXT` | **required** — haiku (triage/extraction) / sonnet (implementation) / opus (design/hard debugging), or a full model id. Decide before starting, use it for the task. |
| `--tags TEXT` | |
| `--no-note-reason TEXT` | needed to add a ticket that is already `done` / `in_prod`: why. Logged as a note. |
| `--no-criteria-reason TEXT` | for automated creators: create the ticket without acceptance criteria, saying why. Logged on the ticket. |
| `--created-at TEXT` | backdate the ticket's created/updated time (ISO date or datetime, e.g. `2026-08-15`) — for importing history, not normal use |
| `--by TEXT` | who's creating this — defaults to `$TIX_AGENT` if set. Used to skip your own entries in your inbox, nothing else. |

`add` refuses a ticket of any type whose description has no acceptance criteria: it exits non-zero and
creates nothing. Write them on their own lines (real line breaks):

```
tix add "Fix login" --project WEB --model sonnet --desc - <<'END'
Users are logged out on refresh.

## Acceptance Criteria
- reloading the page keeps you signed in
END
```

A line starting `Done when: ...` also counts. An empty section or the unfilled template
(`[context]`, `[action]`, `[outcome]`) does not. `--no-criteria-reason "why"` creates the ticket anyway and
logs the reason on it; that entry does not count as the note needed to close it. The web page and API follow
the same rule (API field `no_criteria_reason`). Editing existing tickets never asks for criteria.

`--status blocked` requires `--blocked-on`. `add` warns (never blocks) if `opus` is declared on a
description shorter than 200 characters.

## `tix list`

List tickets, optionally filtered, most urgent first.

Flags: `--status`, `--type`, `--priority`, `--parent`, `--blocked-by`, `--project`, `--team`,
`--assignee`, `--model`, `--blocked-on` — same choices as `add`, all optional, combine as an AND filter.
Assignee matching is case-insensitive.
`--blocked-on ''` lists blocked tickets that are missing a reason.

| Flag | Notes |
|---|---|
| `--open` | everything except `done` and `in_prod` (ignored if `--status` is given) |
| `--tree` | nest children under their parent |
| `--all` | print every match |

On a terminal, or in Claude Code's shell, the first 50 rows are printed and stderr says how many more
there are. Into a pipe the list is always complete.

## `tix show TID`

Show full detail for one ticket (by ticket key or id), including its notes.

## `tix update TID`

Update fields on a ticket (by ticket key or id).

Same flags as `add` (`--title`, `--desc`, `--status`, `--priority`, `--type`, `--parent`,
`--project`, `--team`, `--assignee`, `--model`, `--tags`, `--by`), plus:

| Flag | Notes |
|---|---|
| `--desc TEXT` | REPLACES the description; `-` reads stdin (empty input is refused). |
| `--parent TEXT` | parent ticket key or id. Pass `""` to clear. A parent that would make a loop is refused. |
| `--blocked-by TEXT` | ticket key or id this is stuck behind. Pass `""` to clear. |
| `--blocked-on TEXT` | person or ticket key this waits on. Pass `""` to clear. |
| `--append-desc TEXT` | append to the description (blank line between) instead of replacing it; `-` reads stdin. |
| `--staging-sha TEXT` / `--prod-sha TEXT` | commit id (7-40 hex) live on staging / in production. Pass `""` to clear. |
| `--no-note-reason TEXT` | close a ticket that has no notes: why. Logged as a note. |

Rules (the web API applies the same ones): `--status blocked` needs `--blocked-on` (a value already on the
ticket counts), and a blocked ticket's reason can only be cleared together with its status. `--status done`
or `in_prod` needs at least one note (`tix note add`) or `--no-note-reason`. Declaring `opus` on a
short description warns.

## `tix rm TID`

Delete a ticket (by ticket key or id). Refused while it still has child tickets, or while other
tickets are marked as blocked by it. A full record is kept, and the key is never used again.

| Flag | Notes |
|---|---|
| `--by TEXT` | **required** unless `$TIX_AGENT` is set: who is deleting it. The web page records `web`. |
| `--list` | instead of deleting: list deleted tickets, newest first, with when and by whom. `--all` lifts the limit of 50. |

`tix show --deleted TID` prints one deleted ticket with its notes and history. Plain `tix show` on it still
fails, and says who deleted it.

## `tix search TEXT`

Full-text search across title, description, tags, project, team, assignee, key, and notes.
Every word must appear somewhere on the ticket, in any order; case doesn't matter. For an exact
phrase, put double quotes inside the argument: `tix search '"vendor refund"'`. Prints the first 50
matches, most urgent first, and how many more there are; `--all` prints every match.

## `tix check TID`

Warn if a story has no real Acceptance Criteria section. Never blocks.

## `tix activity`

Recent history across all tickets — new tickets and notes, newest first. Filters combine like
a `WHERE` clause, same as `list`: `tix activity --project tix --status in_progress`.

Flags: `--limit INTEGER` (how many entries to show), plus `--project`, `--team`, `--status`,
`--type`, `--priority`, `--assignee`, `--model`.

## `tix inbox [ASSIGNEE]`

What changed on your tickets since you last checked — field updates and notes on tickets
assigned to you, plus any note anywhere that `@mentions` you by name (e.g. `"@alice check
this"`), all authored by someone else. Reading this marks it seen (doesn't delete anything;
the ticket's own history is unaffected).

`ASSIGNEE` defaults to `$TIX_AGENT` if omitted. Shows the 50 oldest unread items and how many are left;
those stay unread for the next run. Long notes are shortened, and a changed description is reported by size
only (`tix show` has the text).

| Flag | Notes |
|---|---|
| `--all` | everything unread, notes in full |
| `--peek` | look without marking anything as seen: a count and the ticket keys |
| `--since ID` | with `--peek`: only notes with a higher id |
| `--json` | with `--peek`: machine-readable |

On an interactive terminal, other commands print "N ticket(s) changed" when your inbox isn't empty. See the
README's "Multi-agent / multi-user setup" section.

## `tix note add TID TEXT`

Add a note. This is how you FINISH a ticket — a status flip alone tells the next reader
nothing. Before `tix update <KEY> --status done`, always `tix note add <KEY> "..."` covering,
in order:

1. What you actually did — not just what the ticket asked for.
2. Where the output is — file paths, commit hashes, ticket keys, service names. Absolute paths.
3. What you found — the finding, the constraint, the dead end. Highest-value part, most-skipped.
4. What you did NOT do — scope you left, and why.
5. Open questions for whoever owns this — anything you couldn't decide alone.

Write it for someone with none of your context — that's exactly who reads it, including you
next week with the session gone. Say plainly if something failed, was skipped, or is
unverified — a note that reads as success when the work was partial is worse than no note,
because it's trusted.

| Flag | Notes |
|---|---|
| `--author TEXT` | defaults to `$TIX_AGENT` if set |
| `--created-at TEXT` | backdate the note's timestamp (ISO date or datetime, e.g. `2026-08-15`) — for importing history, not normal use |

### Decisions

`tix note add TID TEXT --decision --by NAME [--channel CHANNEL]` records TEXT (the decider's verbatim
words) as a decision note, shown as `[DECISION by NAME via CHANNEL] ...`. Pass `-` as TEXT to read
the note from stdin (safe for backticks, `$VARS` and quotes when the heredoc delimiter is quoted).

## `tix decisions`

List recorded decisions, newest first. Flags: `--project`, `--search` (case-insensitive substring).

## `tix watch`

`tix watch --parent KEY` — tickets created under that epic show up in your `tix inbox`. With no
`--parent`, lists what you watch. `--stop` ends a watch; `--as NAME` (default `$TIX_AGENT`).

## `tix note list TID`

List notes on a ticket.

## `tix project add NAME`

| Flag | Notes |
|---|---|
| `--key TEXT` | 2-letter code for ticket numbers, e.g. `NS`. Auto-derived if omitted. |
| `--folder TEXT` | **required** — absolute path where this project's context/files/downloads live. Created if missing. Not just for codebases — every project gets one. |

## `tix project list` / `tix projects`

List registered projects. `tix projects` is a shortcut for `tix project list`.

## `tix project set-folder IDENTIFIER FOLDER`

Point a project at a new absolute folder path (created unless `--no-create`). `tix project list` flags
projects whose folder is missing.

## `tix project rename IDENTIFIER NEW_NAME`

Rename a project's display name (by its current key or name). The key never changes — ticket
ids like `NS-6` stay valid everywhere they're already referenced.

## `tix team add NAME` / `tix team list` / `tix teams`

Register and list teams. `tix teams` is a shortcut for `tix team list`.

## `tix guard check`

For harness hooks: did this session do real work without touching tix? Prints JSON and always exits 0. Flags:
`--transcript`, `--format [claude-code|lines]`, `--conf`, `--conf-only`, `--checkpoint`, `--session`. See
[ENFORCEMENT.md](ENFORCEMENT.md).
