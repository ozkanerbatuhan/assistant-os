---
title: Rules
created: {{DATE}}
modified: {{DATE}}
type: memory
tags: [memory, rules]
---

# Rules

Written when {{USER}} corrects me. Injected at every session start (budget 4,000 characters, so
keep each rule short). Format: **Rule** + **Why** (required: the incident and date) + **How** if
needed. One source of truth: when a rule changes, edit it here; do not add a second copy.

## 1. Test a component in the conditions it is called in
**Rule:** Run a script or hook the way its real caller runs it (same env, cwd, stdin). Judge health
by outside observation (did the file appear, was the line added), not by the component's own report.
**Why:** A health check can pass 8/8 while the thing it checks never wrote a single file.

## 2. "Check it carefully" means actually check
**Rule:** Before a claim, open the source (the doc page, the real data in the file) and compare with
a working example. If you did not verify, say "not verified".
**Why:** Confident claims built on assumption cost more than the minutes saved.

## 3. Short answers, one topic
**Rule:** One-sentence answer first, detail below. Result, not process.
**Why:** A sentence that does not answer the question is noise.
