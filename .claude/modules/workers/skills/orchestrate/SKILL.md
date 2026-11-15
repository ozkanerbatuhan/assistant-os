---
name: orchestrate
description: Run on any task that contains heavy lifting — reading a long log / transcript / build output / big file, counting or classifying many rows, extracting fields into a table, mechanical conversion, applying the same change to many files — or the moment you think of spawning a sub-agent. You become the conductor: split the work, give the grunt part to free models (worker_task.py), verify every answer, write to the folder yourself. Do NOT run it for a small single-step job.
---

# Orchestrate — you conduct, free models do the heavy reading

Goal: keep the expensive context (yours) for decisions and writing; reading, counting and
converting go to a cheap model. Quality does not drop because every worker answer is verified
and rated.

## 0. Is it worth splitting? (ask this first)
Split when the job has **≥ ~300 lines to read**, **≥ ~20 items** to count or classify, or
**≥ 5 repetitions** of the same conversion. Do not split: a small fix in one file, a job of two
or three commands, a question whose answer is already in your context. When unsure, do not
split — describing a job to a worker costs context too.

## 1. Who does what
| Job | Who |
|---|---|
| Read a long text and extract findings, summarise, "where is the error" | worker `--kind read` |
| Count, extract fields, build a table | worker `--kind extract` |
| Label item by item (messages, rows, records) | worker `--kind classify` |
| Format / template / CSV↔JSON conversion, repetitive text | worker `--kind code` |
| Plan, decide, design, talk to the user | **you** |
| Write to files, commit, run commands | **you** (a worker cannot touch files) |
| Any claim about money, safety, hardware, law | **you** — open the source yourself |
| A job that needs tools or judgement | a Claude sub-agent, sparingly |

**Privacy:** what you send goes to a third party. The script refuses `private/`,
`visibility: private` notes and anything that looks like a secret. It cannot know that a document
belongs to an employer or a customer — you can. Do not send those unless the user said so.

## 2. How to hand out a job
```
PY .claude/scripts/worker_task.py run --task "short label" --kind extract \
    --file <file> [--file <file2>] --prompt "<description>"
```
A worker has no memory and sees only what you give it. A good description:
- **What is wanted** in one sentence + the **output format** exactly (`COUNT=<n>`, a JSON schema, table headers).
- Ask for evidence: "quote the line you relied on verbatim".
- "If it is not in the text write `unknown`." Ask for facts, not opinions.
- End with: "List your assumptions and anything you are unsure of. If the input is missing or
  the task does not fit the text, do not invent — say what is missing."
- Format rules must not contradict each other ("only JSON" and "list your assumptions" cannot
  both hold — pick where the assumptions go).
- Big job → split into parts, one call each. Long description → `--prompt-file`.
- A change across many files: have the worker produce the new content or a conversion table,
  then write the files **yourself with Edit / Write**.

## 3. Verify — never skipped
- Numbers / fields: check two or three examples in the source yourself.
- Classification: look at five random items; more than one wrong → reject the job.
- Generated code: compile it, run it, grep for leftovers of what should have been removed.
- A result that feeds a decision: `--cross` asks a second channel; **DIFFERENT** → open the source.
- The worker said `unknown`: do not fill the gap by guessing. Open the source or tell the user.
- The worker says "no file was given": that is a channel fault. Check the input, rate it `bad`.

## 4. Rate
```
PY .claude/scripts/worker_task.py rate <id> good|partial|bad --note "what I compared it against"
```
A model + job-kind pair that gets `bad` twice comes out of `.claude/workers.json` for that kind.

## 5. Report
One line in your answer: which job went to a worker, which model, how it was verified. Never
present a worker's answer as your own finding; mark what you did not verify as
"worker said, not verified".

## When the channel is down
`PY .claude/scripts/worker_task.py check`. Free tiers hit limits and time out. If no channel
answers, say so in one line and do the job yourself or with a sub-agent — do not wait on it,
and do not run many workers in parallel on a machine that is short on memory.

## Maintenance
`worker_task.py stats --days 7` · model ids per job kind in `.claude/workers.json` (free model
names change often: `opencode models`). The scorecard tracks bad and unverified answers.
