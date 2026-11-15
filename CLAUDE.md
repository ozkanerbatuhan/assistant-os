<!-- assistant-os:bootstrap -->
# assistant-os — not installed yet

This folder is a fresh copy of **assistant-os**, a memory and self-correction system for Claude
Code. It has not been set up. This file is replaced by the real `CLAUDE.md` during setup.

## What to do now
1. Invoke the **`setup`** skill (`.claude/skills/setup/SKILL.md`) and follow it. It introduces
   the system, asks the user which modules they want, and installs them.
2. If the user's first message is about something else, say in one line that the system is not
   set up yet and offer to run setup first. Do not skip it silently: without setup there are no
   hooks and nothing is remembered.

## Hard rules during setup
- **Work only inside this folder.** Do not write to `~/.claude`, global settings, other projects
  or anywhere else on disk. Hooks go to `.claude/settings.local.json`, which Claude Code loads
  only when it is opened in this folder.
- The only module that reaches outside the folder is `mcp-hub`. Install it only if the user picks
  it, and only after showing them exactly what it will change.
- Do not push anything to a git remote. This folder will hold private notes.
- Requirements: Python 3.8+ on PATH (standard library only), git. Check them first.
