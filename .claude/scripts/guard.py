"""Tool guard: stops repeated mistakes with a hook instead of an instruction.

  python guard.py pre     PreToolUse   deny / ask / remind, driven by .claude/guards.json
  python guard.py post    PostToolUse  reminders after a tool ran
  python guard.py list    show active guards
  python guard.py test --tool Bash --command "git push --force"     dry run, prints the decision

Every deny/ask whose guard names a `lesson` is logged as a `recurred` verdict: the lesson was in
memory and the mistake was still attempted. That number is what the scorecard watches.

A guard never crashes the tool call: on any internal error it stays silent (exit 0) and writes
the error to health.json. Blocking a tool must always be a deliberate rule, never a bug.
"""
import json
import os
import re
import subprocess
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import lib  # noqa: E402

GUARDS_FILE = os.path.join(lib.CLAUDE_DIR, "guards.json")
QUIET_DIR = os.path.join(lib.STATE_DIR, "guard-quiet")
COMMIT_RE = re.compile(r"\bgit\b[^|;&]*\bcommit\b")

# ---------------------------------------------------------------- builtins
HEREDOC = re.compile(r"<<-?\s*['\"]?\w+")
PYTHON = re.compile(r"\bpython3?(\.exe)?\b")
# `.replace(` is deliberately absent: read-only one-liners like print(s.replace('\n',' '))
# were 9 of 236 past blocks, all false alarms, each one costing a turn.
WRITES = re.compile(r"\.write\(|write_text\(|open\([^)]*['\"][wa]\+?['\"]")
ESCAPE = re.compile(r"\\[nrtdsbwx0'\"]")


def heredoc_python_write(data):
    cmd = (data.get("tool_input") or {}).get("command") or ""
    m = HEREDOC.search(cmd)
    if not m or not PYTHON.search(cmd):
        return False
    body = cmd[m.end():]
    return bool(WRITES.search(body) and ESCAPE.search(body))


def secret_in_staged(data):
    """On `git commit`: do the staged added lines contain something that looks like a secret?"""
    cmd = (data.get("tool_input") or {}).get("command") or ""
    if not COMMIT_RE.search(cmd):
        return False
    try:
        r = subprocess.run(["git", "diff", "--cached", "--unified=0", "--no-color"],
                           cwd=data.get("cwd") or lib.ROOT, capture_output=True, timeout=4,
                           encoding="utf-8", errors="replace", creationflags=lib.NO_WINDOW)
    except (OSError, subprocess.TimeoutExpired):
        return False
    added = "\n".join(l[1:] for l in (r.stdout or "").splitlines()
                      if l.startswith("+") and not l.startswith("+++"))
    return lib.has_secret(added)


MCP_ADD = re.compile(r"\bclaude\s+mcp\s+add\b|\bmcp(\.exe)?\s+add\b")
MCP_WRITE = re.compile(r"mcpServers[\s\S]*(json\.dump|\.write\(|Set-Content|Out-File)")
MCP_FILE = re.compile(r"\.claude\.json$|\.mcp\.json$|[\\/]\.config[\\/]mcp[\\/]servers\.json$")


def mcp_add(data):
    ti = data.get("tool_input") or {}
    if data.get("tool_name") in ("Edit", "Write"):
        return bool(MCP_FILE.search(ti.get("file_path") or ""))
    cmd = ti.get("command") or ""
    return bool(MCP_ADD.search(cmd) or MCP_WRITE.search(cmd)) and not COMMIT_RE.search(cmd)


BUILTINS = {"heredoc_python_write": heredoc_python_write, "secret_in_staged": secret_in_staged,
            "mcp_add": mcp_add}


# ---------------------------------------------------------------- engine
def guards(event):
    out = []
    for g in lib.read_json(GUARDS_FILE).get("guards") or []:
        if g.get("event", "pre") != event or g.get("off"):
            continue
        if g.get("module") and not lib.enabled(g["module"]):
            continue
        out.append(g)
    return out


def matches(g, data):
    tools = g.get("tools")
    if tools and data.get("tool_name") not in tools:
        return False
    if g.get("builtin"):
        fn = BUILTINS.get(g["builtin"])
        return bool(fn and fn(data))
    text = str((data.get("tool_input") or {}).get(g.get("field", "command")) or "")
    if not text or not g.get("pattern"):
        return False
    if not re.search(g["pattern"], text, re.I):
        return False
    return not (g.get("unless") and re.search(g["unless"], text, re.I))


def quiet_path(g, data):
    return os.path.join(QUIET_DIR, "%s-%s" % (g["id"], lib.session_id(data)))


def is_quiet(g, data):
    minutes = g.get("quiet_minutes")
    if not minutes:
        return False
    try:
        return time.time() - os.path.getmtime(quiet_path(g, data)) < minutes * 60
    except OSError:
        return False


def touch_quiet(g, data):
    try:
        lib.write_text(quiet_path(g, data), str(time.time()))
    except OSError:
        pass


def log_recurrence(g, data):
    if not g.get("lesson") or data.get("dry_run"):
        return
    try:
        lib.append_jsonl(os.path.join(lib.LOG_DIR, "lesson-feedback", lib.month(),
                                      lib.machine_name() + ".jsonl"),
                         {"ts": time.strftime("%Y-%m-%dT%H:%M:%S"), "session": lib.session_id(data),
                          "lesson": g["lesson"], "verdict": "recurred",
                          "note": "guard %s (%s)" % (g["id"], g.get("action"))})
    except OSError:
        pass


def decide(event, data):
    """First deny wins, then first ask; reminders are concatenated. Returns kwargs for lib.emit."""
    hook_event = "PreToolUse" if event == "pre" else "PostToolUse"
    cmd = str((data.get("tool_input") or {}).get("command") or "")
    reminders, ask = [], None
    for g in guards(event):
        if g.get("quiet_if_command") and re.search(g["quiet_if_command"], cmd):
            touch_quiet(g, data)      # e.g. the work log was just written: stay quiet for a while
            continue
        if not matches(g, data):
            continue
        action = g.get("action", "remind")
        msg = "guard[%s]: %s" % (g["id"], g.get("message", ""))
        if action == "deny" and event == "pre":
            log_recurrence(g, data)
            return hook_event, None, {"permissionDecision": "deny", "permissionDecisionReason": msg}
        if action == "ask" and event == "pre":
            ask = ask or (g, msg)
            continue
        if not is_quiet(g, data):
            touch_quiet(g, data)
            reminders.append(g.get("message", ""))
    if ask:
        log_recurrence(ask[0], data)
        return hook_event, None, {"permissionDecision": "ask", "permissionDecisionReason": ask[1]}
    if reminders:
        return hook_event, "\n".join(reminders), {}
    return hook_event, None, {}


def run(event):
    data = lib.read_hook_input()
    hook_event, text, extra = decide(event, data)
    lib.emit(hook_event, text, **extra)


def main(argv):
    mode = argv[0] if argv else ""
    if mode in ("pre", "post"):
        return lib.safe_main("guard", lambda: run(mode))
    if mode == "list":
        for ev in ("pre", "post"):
            for g in guards(ev):
                print("%-4s %-7s %-24s %s" % (ev, g.get("action"), g["id"], g.get("lesson", "")))
        return 0
    if mode == "test":
        data = {"tool_name": lib.arg(argv, "--tool", "Bash"), "session_id": "test", "cwd": os.getcwd(),
                "dry_run": True,
                "tool_input": {"command": lib.arg(argv, "--command", ""),
                               "file_path": lib.arg(argv, "--file", "")}}
        _, text, extra = decide(lib.arg(argv, "--event", "pre"), data)
        print(json.dumps({"context": text, **extra}, ensure_ascii=False, indent=2))
        return 0
    print(__doc__)
    return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
