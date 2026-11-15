---
name: session-close
description: Run before a meaningful session ends, or when the user says "close the session", "let's wrap up", "that's it for today", "write it to memory". Writes the Last-Session section, refreshes thread Summary lines, adds a Journal entry if it mattered, archives overflow, gives lesson verdicts, and checks nothing owed is left behind.
---

# Session close

The mechanical part is a script; the content is yours. Use `python` on Windows, `python3`
elsewhere (below: `PY`).

## 0. Is anything still owed?
"Close if nothing is left" means "finish it if something is left". Before closing, list what the
user asked for in this session. Do what you can do now; write down only what truly depends on
them. Do not close over a half-done task silently.

## 1. Measure
```
PY .claude/scripts/session_close.py status
```
Sizes against limits, threads with a stale or missing Summary line, when Last-Session was written.

## 2. Write `memory/Last-Session.md`
Add ONE new section at the top (below the frontmatter), never overwrite the file — another
session may be writing its own section right now.

```
## [ID] YYYY-MM-DD · <machine>: <what this session was about>

- What was done (with commit hashes, changed files, measured numbers).
- **Decision:** ... (every decision {{USER}} took, in their words where it matters)
- **Next:** the very next step.
- **Open:** what is undecided or blocked, and on whom.
```
ID = the next letter after the newest section (A…Z, then AA, AB…). Keep it to what a reader with
no memory of today needs: results, not the story of how you got there.

If this session already has an automatic section, remove it — yours replaces it:
```
PY .claude/scripts/auto_note.py clear
```

## 3. Update `memory/Threads.md`
For every thread this session touched: add a dated line under it, and rewrite its
`> **Summary (YYYY-MM-DD):** **Status:** … **Next:** … **Open:** …` line. Only that line is
injected at the next session start; a stale one misleads. New ongoing work → new
`### Thread: <name>` under "Active Threads". Finished → move under "Closed Threads".

## 4. Journal (only if it mattered)
A turning point, a decision that changed direction, a mistake worth remembering: two or three
lines at the top of `memory/Journal.md`. Most sessions add nothing here.

## 5. Lessons
```
PY .claude/scripts/lesson_tracker.py pending
```
For each injected lesson give a verdict if you can say it honestly: `helped`, `irrelevant`,
`misled`. If a lesson existed and the mistake was made anyway: `recurred` — and turn it into a
guard (`.claude/guards.json`) or a skill step now, not later.
Did {{USER}} correct you today, or confirm an approach that was not obvious? Write the lesson
(`memory/lessons/<slug>.md` + a line in `INDEX.md`); update an existing lesson rather than
adding a second one. A correction that applies everywhere → `memory/Rules.md` instead.

## 6. Archive
```
PY .claude/scripts/session_close.py archive           # dry run: read what would move
PY .claude/scripts/session_close.py archive --apply   # only if a file is over its limit
```
Nothing is deleted; overflow moves to `memory/archive/` verbatim and `**Decision:**` lines are
copied to `memory/Decisions.md`.

## 7. Work log and modules
- Anything meaningful not yet recorded: `PY .claude/scripts/work_log.py add --summary "..." --ref <path>`.
- `decisions` module on: `PY .claude/scripts/decision_impact.py check --days 1` — a note linked to
  a decision taken today may now be stale; fix it or tell the user.
- `sync` module on: the session-end hook commits and pushes; if you committed by hand, push too.

## 8. Say it
Three lines to the user: what was written where, what is next, what is waiting on them.
