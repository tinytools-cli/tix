# Changelog

All notable changes to tix are documented here. Format loosely follows
[Keep a Changelog](https://keepachangelog.com/en/1.0.0/).

## [0.10.0] - 2026-12-22

**Behaviour change. Check your scripts before upgrading:**

- **A new ticket without acceptance criteria is refused**, for every ticket type, by `tix add`, the web page
  and `POST /api/tickets`. It was a warning, for story/task/bug only. The description needs an
  `## Acceptance Criteria` section or a line starting `Done when: ...`; an empty section or the unfilled
  template does not count. Editing existing tickets is unaffected.
- Scripts that create tickets must add criteria to the description, or pass `--no-criteria-reason "why"`
  (API: `no_criteria_reason`).

### Added
- `--no-criteria-reason`: creates the ticket anyway and logs the reason on it. The entry does not count as the
  note needed to close the ticket.
- The web page's description templates include an `## Acceptance Criteria` section.

## [0.9.0] - 2026-12-22

**Behaviour changes. Check your setup if any of these apply:**

- **The web dashboard answers only to `localhost`, `127.0.0.1` and `[::1]`.** If you open it under any other
  name or IP address (a reverse proxy, a VPN name, `--host 0.0.0.0`), it now returns 403 until you start it
  with `TIX_WEB_HOSTS=name[:port][,more]`. See `docs/INSTALL.md`.
- The web API refuses changes sent by a page from another site or another port (403). Scripts are unaffected.
- The web API needs `Content-Type: application/json` on requests with a body, on every installation: the
  minimum FastAPI version is now 0.132.0.
- Registering a project through the web page or API no longer creates its folder. `tix project add` still does.
- `tix rm` needs `--by NAME` or `TIX_AGENT`, and prints `deleted MY-1 (record kept: ...)` instead of
  `deleted #1`.
- `tix guard check` counts only tool calls that ran and, for tix, that succeeded. Turns that passed because
  some text mentioned `tix add` are now blocked; turns blocked because some text mentioned `git commit` pass.
  Role-conf patterns no longer see chat text or tool output.
- `tix doctor` prints one more line, `web hosts`.

### Added
- Deleted tickets keep a record: `tix rm --list` shows what was deleted, when and by whom, and
  `tix show --deleted KEY` prints the ticket with its notes and history. The record lives in a new table; the
  existing tables are unchanged, so an older tix can still use the same database (its deletes leave no record).
- `TIX_WEB_HOSTS`. `tix init` and `tix doctor` show the names in use.

### Security
- A hostile web page could read and change tickets by pointing its own host name at your machine (DNS
  rebinding). With FastAPI older than 0.132.0, any page could also create tickets, teams and folders.
- `tix guard check --session` could write its checkpoint file outside `~/.tix/guard-checkpoints`.

### Fixed
- `tix guard check` recognises MultiEdit, NotebookEdit and `git -C DIR commit`.

## [0.8.0] - 2026-12-21

**Behaviour changes. Check your scripts if they do any of these:**

- `tix search` and `tix inbox` print at most 50 results, then "N more, use ..." on stderr. `tix list` does
  the same on a terminal and in Claude Code's shell; **into a pipe it still prints everything**. `--all`
  prints everything; `TIX_LIMIT` changes the number, for pipes too (`0` = no limit).
- `tix inbox` marks only what it printed as read. Notes over 500 characters are shortened (`--all` prints
  them in full), and a changed description is reported as `description changed (+120 chars)`.
- `tix add --status done` (or `in_prod`) is refused without `--no-note-reason`.
- `--blocked-on ""` on a `blocked` ticket is refused unless the status changes in the same command.
- The web API applies the same closing and blocked rules as the CLI (400). Before, it had none.
- In the web API, `PATCH` with `parent_id: null` or `blocked_by: null` clears the field; it used to be
  ignored. An unknown numeric ticket id is a 404 everywhere, including as a parent.
- `--desc -` reads the description from stdin; it used to store a literal `-`.
- A parent that would put a ticket underneath itself is refused.
- The `[tix nudge] declared model: ...` line is gone.
- `updated_at` now has microseconds in the database and the API. `tix show` prints it as before.

### Added
- `--all` on `list`, `search` and `inbox`; `TIX_LIMIT`.
- `tix add --no-note-reason`, for importing finished work.
- `tix update --parent ""` removes the parent. In the web page, emptying "parent" or "blocked by" now works.
- Before an upgrade changes the tables of an existing database, tix copies it to
  `tix.db.pre-migration-<date>-<id>` next to the original. If it can't, it stops without changing anything.
- `TIX_NO_UPDATE_CHECK=1` turns off the daily update check.
- Web API: `expected_updated_at` and `no_note_reason` on `PATCH`, `no_note_reason` on `POST`, `brief=true` on
  the ticket list (leaves out descriptions).
- Web page: refreshes itself every 30 seconds, opens and closes tickets from the keyboard (Enter, Escape),
  fits a phone, and shows note times in your timezone.
- The test suite (`tests/`).

### Changed
- Saving in the web page sends only the fields you changed, on a copy read when you opened the ticket, and
  is refused if someone else changed the ticket meanwhile. It used to write every field back, undoing
  other people's edits.
- `tix --help` is about half as long. The reasoning moved to `docs/CONVENTIONS.md`.

### Fixed
- Simultaneous `--append-desc` calls no longer lose text.
- A note that arrives while `tix inbox` is running is no longer marked as read without being shown.
- `tix show`, `update` and `rm` with a number that is no ticket say so, instead of a traceback or "deleted".
- Tickets caught in an existing parent loop are listed again by `list --tree` and the web page.
- Web page: the model and assignee filters work; search combines with the other filters; a team can be
  cleared; editing an old ticket without a model no longer sets "sonnet"; a note that could not be saved
  says so.
- When GitHub can't be reached, the update check waits (up to 3 seconds) once a day, not on every command.
- Upgrading from the oldest database layouts is one transaction, so an interrupted upgrade can be retried.

### Docs
- The quickstart works as written. `docs/COMMANDS.md` covers `init`, `doctor`, `guard`, `check`, `--tree` and
  `--open`. Repaired two sentences in the help text.

## [0.7.1] - 2026-12-21

### Fixed
- A failed web request (deleting a ticket that has children, or sending an invalid status or type)
  no longer leaves the database locked for every other writer until `tix-web` is restarted. Every
  database operation now rolls back and closes on failure.
- The web API answers a refused change with 400 or 409 and the reason instead of a bare 500, and the
  web page shows the reason when a delete is refused.
- `tix rm` on a ticket that still has children, or that other tickets are blocked by, prints which
  tickets are in the way instead of a traceback. Nothing is deleted.
- Simultaneous `tix add` calls in one project no longer fail with `UNIQUE constraint failed`. The same
  fix covers simultaneous `tix project add` calls.
- Tickets sort by priority as urgent, high, med, low in `list`, `search` and the web page. "high" used
  to sort last.
- `tix search` (and the web search box) finds tickets containing all the words, in any order and across
  fields and notes, instead of only the exact phrase. Put double quotes inside the argument for an exact
  phrase: `tix search '"vendor refund"'`. `%` and `_` are matched literally.

## [0.7.0] - 2026-12-21

**Behaviour change:** closing a ticket that has no notes, and setting a ticket to `blocked` without
a reason, now fail (exit 1). Scripts that do either need `tix note add` / `--no-note-reason`, or
`--blocked-on`.

### Added
- `tix update --no-note-reason "<why>"`: close a ticket that has no notes; the reason is logged as a
  note.
- `tix add` warns when a story, task or bug has no `## Acceptance Criteria` section or `done-when`
  line in `--desc`. Warning only.
- `tix add` / `tix update` warn when `--model opus` is declared on a description shorter than 200
  characters. Warning only.
- `tix list --blocked-on ''`: list blocked tickets that are missing a reason.

### Changed
- `--status blocked` (on `add` and `update`) requires `--blocked-on <person or ticket key>`. A value
  already on the ticket counts.
- `--status done` / `in_prod` requires at least one note on the ticket, or `--no-note-reason`.

## [0.6.0] - 2026-12-15

### Added
- `tix init [--project NAME --key KEY]`: first-run setup for a new machine. Creates the database
  (`~/.tix/tix.db`, or `$TIX_DB_PATH`), registers a first project (`General` / `GEN` if none exists
  yet), and prints the database path, version and a pointer to `docs/AGENT_SETUP.md`. Idempotent: a
  second run changes nothing and says so.
- `tix doctor`: read-only health check, one `OK`/`FAIL` line each for database, schema, version and
  whether `tix` is on `PATH`; exits 1 if any check fails. It never creates or writes the database.
- `tix --version`.
- `examples/tix-web.service`: a systemd user unit template for `tix-web` (port 8791 by default).
- `docs/INSTALL.md`: one-command install with `pipx`, then `tix init` and `tix doctor`.

## [0.5.0] - 2026-12-10

### Added
- `tix inbox --peek [--since ID] [--json]`: look at your inbox without consuming it. Returns
  the same set as plain `tix inbox`, but nothing is marked seen and the database is opened
  read-only, so monitors and pingers can check an inbox safely. Plain `--peek` prints an
  `N unread` line and the ticket keys; `--json` adds note id, ticket key, author, ticket
  assignee, whether you were @mentioned, and timestamp, plus `max_note_id`. `--since ID` keeps
  only notes with an id above ID (it can only narrow the set). `--since` and `--json` are
  refused without `--peek`.

### Fixed
- Concurrent read-only commands (e.g. many `tix list` runs at once) no longer fail with
  `database is locked`: startup only takes the write lock when there is actually something
  to backfill, and connections now wait up to 30 seconds for a competing writer instead of
  failing immediately.

## [0.4.0] - 2026-10-31

Note: the version number jumps from 0.2.14 to 0.4.0. The `v0.3.0` tag already exists from the
reverted Telefleet rename (see 0.2.3), so it is not reused.

### Added
- Release stages: two new statuses, `on_staging` (built, live on staging) and `in_prod`
  (live in production), between `in_progress` and `done`; plus `staging_sha` / `prod_sha`
  fields (`tix update KEY --staging-sha ... --prod-sha ...`, 7-40 hex chars, `""` clears).
  `on_staging` still counts as open work; `in_prod` and `done` are closed. List output shows
  `stg:`/`prod:` short shas, and the web UI shows the new statuses, the sha fields and an
  on-staging card. Existing databases are migrated automatically on first run (the status
  CHECK constraint is rebuilt); an older tix release cannot read rows in the new statuses.
- `tix watch --parent KEY` (with `--stop`, `--as`): get new children of an epic in your
  `tix inbox`; bare `tix watch` lists what you watch. The inbox also reports tickets newly
  assigned to you.
- Decision notes: `tix note add KEY TEXT --decision --by NAME [--channel CHANNEL]` records
  someone's verbatim words as a decision, and the new `tix decisions` lists them newest
  first (`--project`, `--search`) so they are checked before the same question is asked again.
- `blocked_on` field: who or what a ticket waits on (a person or a ticket key), set with
  `--blocked-on` on `add`/`update`, filterable with `tix list --blocked-on`, shown as `⏳name`.
  Matching is case-insensitive; ticket keys are stored uppercase.
- `tix update --append-desc TEXT` appends to the description instead of replacing it
  (`-` reads stdin).
- `tix note add KEY -` reads the note from stdin; the help shows a quoted-heredoc pattern so
  backticks and `$VARS` in long notes arrive verbatim.
- `tix project set-folder IDENTIFIER FOLDER` repoints a project whose directory moved, by key
  or name; `tix project list` now flags a project whose folder does not exist.
- Timestamps are displayed in the viewer's timezone (`$TIX_TZ`, then `$TZ`, else UTC). Storage
  stays UTC and output stays ISO-8601 with an offset. The default is UTC, so output is
  unchanged unless you set one of those variables.

### Changed
- The "N ticket(s) changed" inbox line no longer prints on every command: it is silent when
  output is piped, and on a terminal it shows once per change or every 5 minutes. Set
  `TIX_INBOX_NUDGE=1` to always show it, `0` to silence it.
- Assignee names are matched case-insensitively and stored lowercase, so `Alice` and `alice`
  are one person. Existing mixed-case assignees keep matching.

### Fixed
- A note whose text begins with a `--flag`-like word was rejected by the option parser; it is
  now stored as text. A mistyped lone option or empty note text is a clear error, and no error
  path writes a note.

## [0.2.14] - 2026-09-24

### Fixed
- `tix guard check --format claude-code` falsely blocked windows that did contain tix
  activity (TI-95, six firings across two sessions). Transcripts are raw
  JSONL, where a newline inside a command is a literal backslash-n; the `n` counted as a
  letter, so `tix add/update/note` at the start of a line (e.g. right after a heredoc) was
  never recognised. Line-start `tix` calls in a multi-line command now count.

## [0.2.13] - 2026-09-07

### Fixed
- The `--model` nudge printed on `add`/`show`/`update` (`model: <value> -- if you're
  not already running as <value>, spawn a sub-agent...`) was indistinguishable from
  real ticket data on the same stream, and was reported four times as a possible
  prompt-injected line riding along with legitimate output (TI-93). It was always a
  deliberate, static nudge, not injected or generated text -- now prefixed with
  `[tix nudge]` so it reads unambiguously as tix's own commentary, not ticket content.

## [0.2.12] - 2026-08-31

### Fixed
- `tix project add` on an already-registered name silently ignored a changed
  `--folder` and returned the stale row -- the CLI still printed "registered
  project ..." as if it had taken effect, with no warning it was a no-op
  (TI-88, found after a real moved-project folder never actually
  updated). `add` now updates the folder when it differs, errors clearly if
  `--key` conflicts with the existing project's key (changing a key would
  invalidate every ticket key already using it), and reports which of the
  three things happened: registered / updated / already registered.

## [0.2.11] - 2026-08-27

### Changed
- The update-available notice used to just print the same passive line every
  ~24h, forever, until someone upgraded. It now: (1) explicitly tells the
  agent to tell the human and ask if they want it upgraded, (2) fires once
  when a new version first appears, (3) reminds once more if ~2 days pass
  with no upgrade, then (4) goes quiet on that version for good. A genuinely
  newer release resets the cycle; upgrading clears it outright.

## [0.2.10] - 2026-08-27

### Changed
- The `--model` nudge added in 0.2.9 was scoped to `haiku` only, on the assumption
  that an expensive session doing cheap work was the only direction worth
  flagging. It's for any model -- an under-powered
  session grinding through work that should have escalated is the same problem
  in the other direction, and `--model` is a dispatch instruction either way,
  not documentation. `tix add`/`show`/`update --status in_progress` now nudge
  for whatever model a ticket declares, naming it in the message.

## [0.2.9] - 2026-08-27

### Added
- A soft nudge on `--model haiku` tickets: `tix add`, `tix show`, and `tix update
  --status in_progress` now print a one-line stderr reminder to actually spawn a
  haiku sub-agent for the work rather than doing it in a more expensive session.
  `--model` records intent, not what actually ran the work, and tix has no way to
  detect the calling session's real model (no env var exposes it) -- so this can't
  catch a genuine mismatch, only remind at every point an agent touches a
  haiku-tagged ticket, including right before picking it up. Never blocks, same
  tone as every other tix nudge.

## [0.2.8] - 2026-08-27

### Changed
- The GitHub org moved: `tix-cli` -> `tinytools-cli` (the org is
  becoming a small family of standalone tools, not just tix). Updated the
  update-check URL, README, and the enforcement adapter's doc pointer to match --
  the update-check nudge would have silently stopped working against the old,
  now-redirected org otherwise. Repo URLs under the old org continue to redirect.

## [0.2.7] - 2026-08-27

### Added
- `tix check <key>` — warns if a `--type story` ticket has no real Acceptance
  Criteria (missing section, or the unfilled `[context]`/`[action]`/`[outcome]`
  template left in place). Never blocks; a warning signal only. No-ops for any
  other ticket type.
- The `story` description template is now a real scrum-style template: "As a
  [role], I want [goal], so that [benefit]" plus a Given/When/Then Acceptance
  Criteria section, with inline guidance on why each part matters rather than
  just brackets to fill in.

## [0.2.6] - 2026-08-27

### Added
- Web dashboard: `?ticket=<key>` in the URL opens that ticket's modal on load --
  a deep link for other tools to point directly at a ticket instead of just
  linking to the dashboard's root.

## [0.2.5] - 2026-08-26

### Added
- tix now checks once a day whether a newer release is available and prints a
  one-line nudge (with a link to the release) if so -- same pattern as the
  existing "N ticket(s) changed" inbox notification. Silent when up to date,
  offline, or running from an uninstalled dev copy.

## [0.2.4] - 2026-08-26

### Added
- `tix search` now shows a preview of the description under each match, since the
  match may be in the description or a note rather than the title -- previously an
  agent had to open every candidate with `tix show` to tell if it was relevant.
  `--desc` help text and `docs/AGENT_SETUP.md` now nudge toward leading a
  description with a one-line purpose (like a commit message subject) so the
  preview is actually useful.

## [0.2.3] - 2026-08-25

### Reverted
- **The v0.3.0 "Telefleet" rename is reverted.** That release renamed the package/repo/CLI
  from `tix` to `telefleet`. Turned out to be a miscommunication: tix stays tix, standalone,
  as it was before. Telefleet is a separate, larger name for something tix will be *part of*
  later, not a replacement for it. v0.3.0 briefly existed as a real published release (repo
  rename, PyPI-style package rename, GitHub Release) — rather than rewrite that history, this
  is a forward-fixing revert back to the 0.2.2 state. If you installed v0.3.0, reinstall from
  this version.

## [0.2.2] - 2026-08-25

### Changed
- `tix guard check`'s block reason now tells you to pick the ticket type deliberately
  instead of just nudging you to file something. It previously enforced *that* you
  file, never *what* — which meant real bugs were landing as notes on task tickets,
  readable only to someone who already knew to open that ticket. The message now
  spells out `--type bug` (something was broken, even if fixed in the same breath)
  vs `task` (a unit of work) vs `story`/`epic` (larger scope).

## [0.2.1] - 2026-08-25

### Fixed
- `tix guard check --conf <role-conf>` now **extends** the built-in default work
  patterns instead of silently replacing them. A role-conf naturally reads as "the
  extra things my job does that the defaults miss" — replacing meant a role with a
  conf quietly stopped being checked for file edits, `rm`, `git commit`, etc. Found
  by an external adopter trying to migrate onto `guard check`. Added `--conf-only`
  (and `TIX_GUARD_CONF_ONLY=1` for the Claude Code adapter) to restore the old
  full-replace behavior for a role that wants to declare its complete rule set.
  `guard check` now also announces which patterns are active on stderr, so this
  isn't silent either way.

## [0.2.0] - 2026-08-25

### Added
- `tix guard check` — a harness-agnostic enforcement primitive that checks whether
  recent agent activity in a session transcript matches "did real work" patterns,
  with a role-conf system for custom pattern sets. Ships with a Claude Code Stop-hook
  adapter (`adapters/claude-code-stop-hook.sh`).
- Web dashboard: tree view for epics with an "unresolved" default filter (external
  contribution, #1).
- Web dashboard: stat cards are clickable and filter the ticket list by status.
- Web dashboard: assignee filter dropdown; clicking a leaderboard name filters by
  that person.
- Web dashboard: tix logo as favicon and inline header icon.
- `tix note add` (CLI and web) now requires an author — a note with no author is
  unreadable history. The web UI asks once per browser and remembers it.
- Web dashboard: type-aware description placeholders in the ticket modal, plus a
  `/` trigger that opens a menu to insert full template snippets per ticket type
  (bug/story/task/epic/support).
- Web dashboard: `@` autocomplete when writing a note, sourced from known assignees.

### Changed
- Web dashboard: epics get a small purple dot, bugs get a bug icon, the `key`
  column is renamed to `#`, and tickets nested under an epic are indented further.
- Web dashboard leaderboard: shows open/done ticket counts all-time per assignee;
  dropped the rolling 7-day column.

### Docs
- Documented `tix inbox` and `@mention` notifications, plus a full command
  reference (`docs/COMMANDS.md`).
- Added `docs/AGENT_SETUP.md` — a paste-ready instructions block for wiring tix
  into an agent's system context.

## [0.1.0] - 2026-08-24

Initial release: minimal, agent-native ticket tracker. CLI-first (`tix`), SQLite-backed,
with an optional web dashboard (`tix-web`).
