# Changelog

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
