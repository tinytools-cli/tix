# Conventions behind tix

`tix --help` says how to use the commands. This is why the fields and rules are the way they are.

## Size

- **project**: a multi-month or permanent initiative.
- **epic**: weeks to a month of work, the biggest thing that goes in a project.
- **story / task / bug / support**: an hour to a couple of days.

If something will take more than a couple of days, it isn't a task: make it an epic and break it into
tasks under it (`--parent`).

## `--model` is a decision, made before starting

Choose the model to fit the task, to keep cost down and quality up, instead of inheriting a default.

- **haiku**: triage, classification, extraction, checks against a clear rule.
- **sonnet**: ordinary implementation, day-to-day work.
- **opus**: design, hard debugging, judgement with consequences.

Recurring work is where an oversized default costs you: a one-off on the wrong model costs once, a job
that wakes every few hours is a standing bill. Where being wrong is expensive (deletion, credentials,
anything outward-facing), pay for the better model.

Then use that model for the work. tix records the choice and can't check it. If parts of the work need
different models, file separate tickets.

## Say how it will be checked, before starting

A ticket needs acceptance criteria: an `## Acceptance Criteria` section, or a `Done when: ...` line, saying
what someone else can check without asking what "done" means. `tix add` refuses a ticket without them
(`--no-criteria-reason` is the way out for automated creators, and is logged).

## Finishing means a note, not a status

Write the note for someone with none of your context, which includes you next week:

1. What you actually did, not just what the ticket asked for.
2. Where the output is: absolute paths, commit hashes, ticket keys, service names.
3. What you found: the finding, the constraint, the dead end. The most useful part, and the most skipped.
4. What you did not do, and why.
5. Open questions you couldn't decide alone.

Say plainly if something failed, was skipped or is unverified. A note that reads as success when the work
was partial is worse than none, because it is trusted.

tix therefore refuses to close a ticket that has no notes (`--no-note-reason` is the way out, and is
logged), and refuses `blocked` without `--blocked-on`: "blocked" alone doesn't tell anyone whose move it is.

## A ticket is history, not a current-state document

It records a decision and what it cost: why X was set to Y, when, and which dead ends came first. Don't
edit a closed ticket to keep it current; that destroys the record. What is true right now belongs in a
document, and the ticket links to it. A later change to something closed is a new ticket.
