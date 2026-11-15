---
name: inbox-process
description: Process the raw notes waiting in inbox/. Run when the user says "process the inbox", "look at the inbox", "what's in the inbox", or after asking and getting a yes when session start shows "[Inbox] N unprocessed". Files each note where it belongs, merges its information into existing notes, and archives the original.
---

# Inbox

`inbox/` is raw capture: anything dropped there by the user, a phone shortcut or a script.
Processing = each item ends up as knowledge in the right place, and the inbox is empty again.

## 1. Read everything first
List `inbox/` (skip `README.md`). Read every item before touching any: several often belong
together. For each one decide what it is:

| Kind | Goes to |
|---|---|
| Task / "do this later" | the relevant thread in `memory/Threads.md` (**Next** / **Open**), or a deferred list note |
| Decision the user took | `**Decision:** …` line in the related note + the thread |
| Knowledge / research / link | `notes/<area>/…` — merge into an existing note if one covers it |
| Project idea | the project's note, or `notes/ideas/…` with `status: idea` |
| Correction of how you work | a lesson (`memory/lessons/`) or a rule (`memory/Rules.md`) |
| Unclear / needs the user | leave it, ask one question at the end |

## 2. Low risk: just do it. High risk: ask or draft.
- Filing, tagging, linking, merging a fact into an existing note: do it without asking.
- Researching the topic, deciding something, writing long authoritative-looking content: ask
  first, or leave a `status: draft` note that states the source and what is missing.
- A link is not knowledge until someone read it. Do not summarise a page you did not open; file
  it as "unread" with the URL.

## 3. Write
- Every new note gets frontmatter: `title, created, modified, type, status, tags`.
- Prefer updating an existing note over creating one (one truth, one file).
- Link related notes with wikilinks. Inside a template or example, put the syntax in a code
  span so it does not create a ghost note.
- Anything that looks like a secret (key, password, token): do not copy it into notes. Move the
  original to `private/` and tell the user what kind of secret it was.

## 4. Archive the originals
Move each processed item to `inbox/processed/YYYY-MM/` (create it). Never delete: the raw
wording sometimes matters later. Items waiting on the user stay in `inbox/`.

## 5. Report
One line per item: what it was → where it went. Then the questions, at most three, each
answerable in a few words. Record the run:
`PY .claude/scripts/work_log.py add --summary "Inbox: N items processed, M waiting" --ref inbox`
