---
name: weekly-review
description: Weekly maintenance of the memory system. Run when the user says "weekly review", "tidy the memory", "clean up memory", "contradicting notes", or offer it at session start when the last review was 7+ days ago. One guided pass over the scorecard, lessons that recur / mislead / never help, contradicting lessons, stale threads, deferred work and the inbox; every change decision is the user's.
---

# Weekly review

You measure and propose; {{USER}} decides. Collect the findings first, then ask in one batch —
not one question per finding. Use `python` on Windows, `python3` elsewhere (below: `PY`).

## 1. Measure (run all, read all)
```
PY .claude/scripts/scorecard.py --days 7
PY .claude/scripts/lesson_tracker.py report --days 60
PY .claude/scripts/memory_audit.py
PY .claude/scripts/session_close.py status
PY .claude/scripts/work_log.py recap --days 7
PY .claude/scripts/doctor.py
```
With the `decisions` module: `PY .claude/scripts/decision_impact.py check --days 7`.

## 2. Repeated mistakes — first, always
Every lesson with `recurred >= 1` marked UNPROTECTED: text was not enough. For each, propose
one of:
- a **guard** in `.claude/guards.json` (a pattern on the command or file path, `deny` / `ask` / `remind`);
- a **step in a skill** that is always opened for that kind of work;
- a **script** if "How to apply" is a command.
Write it now if the user agrees. Then test it: `PY .claude/scripts/guard.py test --tool Bash --command "<the bad command>"`.

## 3. Lessons
- **Misleading** (misled ≥ 1): fix the wording or delete. Show the lesson and the note of what went wrong.
- **Never helped** (irrelevant ≥ 3, helped 0): narrow the `description` so it stops matching, or delete.
- **Similar pairs / correction traces** from `memory_audit.py`: two files on one topic → merge into
  the older file, delete the other, fix `INDEX.md`. One truth, one file.
- **Undecided** (scorecard `lesson_undecided` red): sample up to 10 injected lessons without a
  verdict, open the session's work, and give honest verdicts. Do not guess "irrelevant".
- **No confidence label**: label the most injected ones (`single-incident | repeated | measured`).

## 4. Threads
- Stale Summary (21+ days): still alive? Refresh the Summary line, or move to Paused / Closed.
- A thread without a Summary line: write one.
- Over the size limit: `PY .claude/scripts/session_close.py archive --apply` after reading the dry run.

## 5. Rules and CLAUDE.md
- `memory/Rules.md` is injected every session (budget 4,000 chars). A rule that never fires or
  duplicates a guard: shorten or move its detail to a note.
- A rule the user had to repeat this week: it is not working as text. Guard or skill step.

## 6. Open work
From thread **Next** / **Open** lines and any deferred list: what is older than 30 days? For
each: do / defer with a date / drop. Do not carry dead items forever.

## 7. Inbox and health
- Items in `inbox/`: offer the `inbox-process` skill.
- Any `FAIL` from doctor: fix it in this session.
- New version (`PY .claude/scripts/update.py check`): mention it.

## 8. Close the review
Write the outcome where it lives (lessons, guards, threads). Then:
`PY .claude/scripts/work_log.py add --summary "Weekly review: <numbers and what changed>" --ref memory/lessons/INDEX.md`
and a three-line summary to the user: what changed, which red lines remain, what needs their decision.
