# Lessons index

One lesson = one file in this folder = one fact. This index is one line per lesson, no content.
Before adding a lesson look for an existing file that covers it and update that file instead.
Delete lessons that turned out to be wrong.

Lesson file format:

```markdown
---
name: short-kebab-case-slug
description: one line used to decide relevance during recall
type: feedback | project | reference | user
confidence: single-incident | repeated | measured
---
The fact. For feedback/project lessons add:
**Why:** the incident, with date.
**How to apply:** what to do next time (a command, if there is one).
```

## Verification and diagnosis
- [Heredoc escape corruption](heredoc-escape-corruption.md) — writing a file from Python inside a shell heredoc melts backslash escapes; use Write/Edit
- [Secret scan before commit](secret-scan-before-commit.md) — scan staged changes for keys/tokens before every commit; report the kind, never the value
