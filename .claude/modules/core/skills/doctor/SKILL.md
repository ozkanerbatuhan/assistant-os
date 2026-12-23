---
name: doctor
description: Health check of the memory system. Run when the user says "doctor", "check the system", "is memory working", "why didn't you remember", when session start shows a "WARNING (system health)" line, after an update, or on a new machine. Runs hooks the way Claude Code runs them and reads their real output, then explains and fixes what failed.
---

# Doctor

```
PY .claude/scripts/doctor.py        # python on Windows, python3 elsewhere
```
Read-only. `FAIL` = broken, `warn` = works but needs attention. Report the count first
(`N ok, N warn, N FAIL`), then only the lines that are not ok.

## What each failure means and what to do

| Check | Usual cause | Fix |
|---|---|---|
| installed | setup never ran | `setup` skill |
| memory/<file> | file deleted or empty | restore from git, or `PY .claude/scripts/setup.py init` (never overwrites existing files) |
| machine manifest + settings | new machine, tool installed/removed, hooks edited | `PY .claude/scripts/machine.py setup`, then open a new session |
| hooks registered | `settings.local.json` out of date | `PY .claude/scripts/setup.py apply` |
| SessionStart injects the bridge | Last-Session.md has no `## ` section, or a script error | read the detail; run `echo {} \| PY .claude/scripts/hook.py start` and look at `.claude/.state/health.json` |
| SessionStart under the 10K cap | bridge budget too high | lower `budgets.bridge` in `.claude/installed.json`; archive |
| guard stops a force push | `guards.json` invalid JSON or guard removed | `PY .claude/scripts/guard.py list`; fix the JSON |
| recall finds a lesson | index stale or starter lesson deleted | `PY .claude/scripts/recall.py rebuild`; `PY .claude/scripts/recall.py --q "..."` |
| background health | a detached job failed (sync, daily log, scorecard) | read the message; the entry clears itself when that job next succeeds |
| size … | memory file over twice its limit | `PY .claude/scripts/session_close.py archive --apply` |
| lessons indexed | lesson file without a line in INDEX.md | add the line (or delete the lesson if it is wrong) |
| worker channel | OpenCode missing / no api channel | install OpenCode or configure `.claude/workers.json` |
| sync remote is private | branch tracks the public template | add your own private remote (the message shows the commands) |
| mcp hub running | proxy not started | `PY .claude/scripts/mcp_hub.py start` |

## Rules for diagnosing
- Do not diagnose from indirect evidence. Get the actual output or log line first.
- "The script says it is fine" is not evidence. Look for the outside effect: was the file written,
  was the line appended, does the hook print JSON.
- A hook change only takes effect in a NEW session. If you changed hooks, say so.
- Never print the contents of `settings.local.json` into the chat (it can hold keys).

## Settings you can tune (`.claude/installed.json`)
```
"budgets": {"bridge": 3000, "threads": 9500, "rules": 4000, "recall": 4000}   # chars injected; 0 = off
"archive_limits": {"Last-Session.md": 6000, "Threads.md": 15000}
"recall": {"stem": 5}            # 4 suits agglutinative languages (Turkish, Finnish…)
"daily_summary": "local"         # or "model" (background Haiku call per session)
"scorecard_targets": {"no_memory": [15, 35]}
```
Your own hooks: `.claude/hooks.local.json` (same format as `hooks.json`), then
`PY .claude/scripts/setup.py apply`. Your own tools to probe: `.claude/tools.json`.

## Also useful
- `PY .claude/tests/test_system.py` — the test suite, for changing assistant-os itself (runs in a
  temporary copy, touches nothing here, can take minutes).
- `PY .claude/scripts/lesson_tracker.py report` — lessons that recur, mislead or never help.
- `PY .claude/scripts/scorecard.py` — outcome metrics with what to do about each red line.
