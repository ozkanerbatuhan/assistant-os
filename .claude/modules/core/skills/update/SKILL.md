---
name: update
description: Update assistant-os to the latest published version. Run when session start shows "[Update] Version X is available", or the user says "update", "is there a new version", "upgrade the system", "roll back the update". Shows what changed, updates system files only, keeps all memory and notes, re-generates hooks, runs the tests.
---

# Update

Use `python` on Windows, `python3` elsewhere (below: `PY`).

## 1. Check
```
PY .claude/scripts/update.py check --force
```
"up to date" → say so and stop. "could not check" → say why (offline, upstream not set); stop.

## 2. Tell the user what will happen (one short paragraph, then proceed if they agreed)
- Replaced: scripts, module skills, templates, tests, README/CHANGELOG.
- Merged: `guards.json` (new guards added, theirs untouched).
- Never touched: `memory/`, `notes/`, `inbox/`, `log/`, `private/`, `CLAUDE.md`, their own skills.
- Every replaced file is backed up under `.claude/.state/backup-<timestamp>/`.

If the working tree has uncommitted changes in `.claude/scripts` that the user made on purpose
(`git status --short .claude/scripts`), show them first: an update will replace those files
(the backup keeps their version). Ask before continuing.

## 3. Apply
```
PY .claude/scripts/update.py apply
```
Read the JSON it prints: `from`, `to`, `replaced`, `added`, `new_guards`, `tests`.

## 4. Verify
- `tests` must say `passed`. If it says `FAILED`: show the output, then
  `PY .claude/scripts/update.py rollback` unless the user wants to debug.
- `PY .claude/scripts/machine.py check` → "machine: healthy".
- `echo {} | PY .claude/scripts/hook.py start` → prints JSON.

## 5. Report
Three lines: old → new version, what changed (from the "What changed" section; new modules get
one line each — offer to enable them with the `setup` skill), where the backup is.
Then: **"open a new session"** — changed hooks only load in a new Claude Code session.

Record it: `PY .claude/scripts/work_log.py add --summary "Updated assistant-os <old> -> <new>" --ref .claude/VERSION`

## Roll back
`PY .claude/scripts/update.py rollback` restores the files replaced by the last update and
removes the files it added. Memory and notes were never changed, so nothing there to restore.
