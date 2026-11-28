# Changelog

## v0.2.0

- **Onboarding:** setup is now a short interview — name, how to be addressed, assistant name,
  language, tone, role, current work, goals, machines. Answers live in the profile
  (`onboarding.py set|show|missing|skip`) and fill the "About" block of `memory/Core.md`.
  Until the profile is complete, every session start carries an `[Onboarding]` line that asks
  the assistant to collect one or two missing fields at a natural moment.
- **Folder layout:** `setup.py init --layout numbered` creates `notes/100-Command-Center` …
  `notes/900-Archive` with a README each. `flat` (default) keeps `notes/` free-form.
- **Context-fill reminder (core):** a Stop hook reads the context size from the transcript tail;
  past 200k tokens and every +100k after, the turn pauses once to write a work-log record and an
  interim Last-Session line. `[no-save]` in a message skips it.
- **New module `lesson-areas`:** field-specific lesson indexes (`memory/lessons/INDEX-<area>.md`,
  defined in `areas.json`) are injected once per session when a tool touches a matching file.
  Existing installs: `setup.py enable lesson-areas`, then create `memory/lessons/areas.json`.
- 42 end-to-end tests.

## v0.1.0

First public version.

- **Core:** session bridge, thread summaries, rules, lessons with local BM25 recall, lesson
  verdicts and recurrence tracking, tool guards (`guards.json`), work log, automatic handover
  note, machine manifest, doctor, self-update with backup and rollback.
- **Modules:** project-cards, scorecard, decisions, daily-log, sync, inbox, weekly-review,
  workers (OpenCode / OpenAI-compatible), mcp-hub (avelino/mcp), brain-web.
- **Skills:** setup, update, session-close, doctor, inbox-process, weekly-review, orchestrate,
  mcp-hub.
- 35 end-to-end tests; hooks are exercised with JSON on stdin in a temporary install.
