---
name: heredoc-escape-corruption
description: Writing a file with Python inside a shell heredoc interprets backslash escapes twice and corrupts string literals; write code with the Write/Edit tools
type: feedback
confidence: repeated
---
When a shell heredoc feeds Python code that writes a file, escapes such as `\n`, `\d`, `\"` are
interpreted once more than intended: a `\n` meant to stay literal inside generated C#/JS/regex
source becomes a real newline and the output file is silently broken.

**Why:** This mistake kept coming back even though the lesson was in memory, which is exactly why
it is now enforced by a guard (`heredoc-python-write` in `.claude/guards.json`) instead of by text.

**How to apply:** Change files with Edit/Write. If a script is really needed, Write it to a `.py`
file first, then run it.
