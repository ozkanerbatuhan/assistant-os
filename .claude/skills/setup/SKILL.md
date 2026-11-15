---
name: setup
description: Install or reconfigure assistant-os in this folder. Run on the first session in a fresh clone (CLAUDE.md says "not installed yet"), or when the user says "set up", "install", "turn on / turn off a module", "what modules are there", "reconfigure". Introduces the system, lets the user pick modules, runs the installer, verifies it with real hook calls.
---

# Setup

Everything stays inside this folder. Never write to `~/.claude` or other projects (the `mcp-hub`
module is the single, announced exception). Use `python` on Windows and `python3` elsewhere
(below: `PY`).

## 1. Check the ground
```
PY --version                         # 3.8+
git --version
PY .claude/scripts/setup.py status   # JSON: installed?, modules, missing tools
```
If Python is missing, stop and tell the user how to install it. If `installed` is already true,
skip to step 5 (reconfigure).

## 2. Introduce the system (short)
Tell the user, in their language, in about ten lines:
- What it is: Claude Code that **remembers** across sessions and **stops repeating mistakes**.
- How: hooks inject the last-session bridge, thread summaries, rules and relevant lessons;
  guards block known mistakes before they run; a work log and scorecard measure outcomes.
- It lives in this folder only; memory is plain Markdown they can read and edit.
- Core is always on. The rest is optional — list each optional module from `status` with its
  one-line `summary`. Mention `missing_tools` and `touches_outside_folder` where present.
Full descriptions are in `README.md`; do not paste the README.

## 3. Ask
Use AskUserQuestion (multi-select for modules). Ask only what you cannot default:
1. **Modules** — which optional modules to enable. Recommend for a first install:
   `project-cards`, `scorecard`, `decisions`, `inbox`, `weekly-review`. Offer `workers`,
   `mcp-hub`, `sync`, `daily-log`, `brain-web` with their cost stated (external tool, touches
   files outside the folder, needs a private remote, uses Claude quota, opens a local port).
2. **Assistant name** — what the assistant is called (default: Assistant).
3. **User name** and **language** — how to address the user, which language to speak.
4. **Detach from the public repo?** — recommended yes: renames git remote `origin` to
   `upstream` so private notes cannot be pushed to the public template by accident.

## 4. Install
```
PY .claude/scripts/setup.py init --assistant "<name>" --user "<name>" --language "<lang>" \
     --modules a,b,c [--detach]
```
This creates `memory/` from templates (existing files are never overwritten), writes the real
`CLAUDE.md`, generates `.claude/hooks.json` and `.claude/settings.local.json`, copies the skills
of the enabled modules, and probes this machine's tools.

Then, per module the user picked:
- `workers` and OpenCode is missing → tell them how to install it (https://opencode.ai), then
  `PY .claude/scripts/machine.py setup`.
- `mcp-hub` → open the `mcp-hub` skill and follow it (it shows what it will change first).
- `sync` → ask for their **private** remote URL: `git remote add origin <url>`. Never the public one.

## 5. Reconfigure (already installed)
```
PY .claude/scripts/setup.py enable <module> [...]
PY .claude/scripts/setup.py disable <module> [...]
```
Disabling keeps all notes and logs; it only removes the hooks and the module's skills.

## 6. Verify — in the caller's conditions, not by trusting the installer
```
PY .claude/tests/test_system.py              # all green
PY .claude/scripts/machine.py check          # "machine: healthy"
echo {} | PY .claude/scripts/hook.py start   # must print JSON with additionalContext
PY .claude/scripts/guard.py test --tool Bash --command "git push --force origin main"   # "ask"
```
If any of these fails, show the output and fix it before saying setup is done.

## 7. First memory
- Ask the user two or three questions (what they do, what they are working on now, what matters
  most) and write the answers into `memory/Core.md` → "About". Add one real thread to
  `memory/Threads.md` if they named ongoing work.
- Write a `memory/Last-Session.md` section for this setup session.

## 8. Hand over
Say plainly: **hooks start working in the next session — close this one and open Claude Code
again in this folder.** The first line of the new session should show `[Memory - Last Session]`
and `[Machine] …`. Mention: `doctor` skill for health, `update` skill for new versions.
