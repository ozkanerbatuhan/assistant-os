# Notes

Knowledge and project notes. Organise the folders any way you like; the search covers all of it.

Each note starts with frontmatter:

```yaml
---
title: Note title
created: {{DATE}}
modified: {{DATE}}
type: note        # note | project | research | idea ...
status: active    # active | draft | paused | done
tags: []
---
```

- `status: draft` = written by the assistant without full verification; it states its sources and
  what is missing.
- `visibility: private` in the frontmatter keeps a note out of search and automatic context.
- Anything in `private/` (next to this folder) is git-ignored and never read automatically.
