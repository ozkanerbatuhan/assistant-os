"""Automatic handover note: if a session ends without "close the session", Last-Session is not left empty.

Flow:
  - While working the assistant takes small notes: work_log.py add (every meaningful piece).
    hook.py prompt reminds after 6 messages without one.
  - When the session ends (hook.py end) and Last-Session was not written in this session, this
    script adds a `## [auto·<session>] ...` section built from those notes. Labelled automatic, short.
  - If the user says "close the session", session-close writes the full section and removes this
    session's automatic one with `auto_note.py clear` (the full section replaces it).

  python auto_note.py write --start EPOCH --session ID --prompts N --transcript PATH
  python auto_note.py clear [--session ID]      # default: CLAUDE_CODE_SESSION_ID
  python auto_note.py list

Nothing is written when the session has no work record AND fewer than MIN_PROMPTS messages
(a short session with nothing critical may be left unclosed on purpose).
"""
import datetime as dt
import json
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import lib  # noqa: E402
import work_log  # noqa: E402

MIN_PROMPTS = 8
HEAD = re.compile(r"(?m)^## \[auto·([0-9a-f]{8})\][^\n]*\n")
arg = lib.arg


def path():
    return os.path.join(lib.MEMORY_DIR, "Last-Session.md")


def records(start_epoch, sid):
    """This session's work records, oldest first. Records without a session id: machine + time range."""
    since = dt.datetime.fromtimestamp(int(start_epoch)).astimezone()   # records are truncated to the second
    out = []
    for when, meta, body, _ in work_log.records():
        if when < since:
            break
        if meta.get("machine") != lib.machine_name():
            continue
        if meta.get("session") and sid and meta.get("session") != sid:
            continue
        out.append((when, meta.get("project", ""), body.split("\n", 1)[0][:400]))
    return list(reversed(out))


def sections(text):
    """[(session, start, end)] - text ranges of the automatic sections."""
    out = []
    for m in HEAD.finditer(text):
        nxt = re.search(r"(?m)^## \[", text[m.end():])
        out.append((m.group(1), m.start(), m.end() + nxt.start() if nxt else len(text)))
    return out


def wrote_memory(transcript):
    """Did THIS session write Last-Session.md (from its own transcript)? With Edit/Write, or with a
    shell command that carries the heading of a section now in the file.
    The file's mtime is not enough: a parallel session may have written it."""
    heads = [h for h in re.findall(r"(?m)^## \[[^\n]+", lib.read_text(path(), "")) if not h.startswith("## [auto")]
    try:
        f = open(transcript, encoding="utf-8", errors="replace")
    except OSError:
        return False
    with f:
        for line in f:
            if '"tool_use"' not in line:
                continue
            try:
                d = json.loads(line)
            except ValueError:
                continue
            for c in (d.get("message") or {}).get("content") or []:
                if not isinstance(c, dict) or c.get("type") != "tool_use":
                    continue
                given = c.get("input") or {}
                if c.get("name") in ("Edit", "Write") and "Last-Session" in str(given.get("file_path")):
                    return True
                if c.get("name") in ("Bash", "PowerShell") and any(h in str(given.get("command")) for h in heads):
                    return True
    return False


def write(argv):
    """Returns "records" / "empty" when a section was written (built from work records / without
    any), False when nothing was written."""
    sid = (arg(argv, "--session") or "")[:8]
    try:
        start = float(arg(argv, "--start", "0"))
        prompts = int(arg(argv, "--prompts", "0"))
    except ValueError:
        return False
    if not re.match(r"^[0-9a-f]{8}$", sid) or not start:
        return False
    if wrote_memory(arg(argv, "--transcript") or ""):
        return False
    text = lib.read_text(path(), "")
    if not text:
        return False
    recs = records(start, sid)
    if not recs and prompts < MIN_PROMPTS:
        return False
    now = dt.datetime.now()
    title = (recs[-1][2] if recs else "session without records").split(". ")[0][:90]
    proj = next((r[1] for r in reversed(recs) if r[1]), "")
    lines = ["## [auto·%s] %s · %s: %s%s" % (sid, now.strftime("%Y-%m-%d"), lib.machine_name(),
                                             (proj + " — ") if proj else "", title),
             "",
             "> **Automatic note** — the session ended without being closed (%d messages, %s). Built from "
             "the notes taken during the work; it may lack decisions and the Next / Open lines."
             % (prompts, now.strftime("%H:%M"))]
    for when, pr, body in recs:
        lines.append("- %s%s %s" % (when.strftime("%H:%M"), (" [%s]" % pr) if pr else "", body))
    if not recs:
        lines.append("- No work record was taken in this session.")
    block = "\n".join(lines) + "\n\n"
    old = [(s, a, b) for s, a, b in sections(text) if s == sid]
    if old:                                    # same session closed again (resume): refresh
        _, a, b = old[0]
        text = text[:a] + text[b:]
    m = re.search(r"(?m)^## \[", text)
    pos = m.start() if m else len(text)
    text = text[:pos] + block + text[pos:]
    text = re.sub(r"(?m)^modified: .*$", "modified: %s" % now.strftime("%Y-%m-%d"), text, count=1)
    lib.write_text(path(), text)
    return "records" if recs else "empty"


def clear(argv):
    sid = (arg(argv, "--session") or os.environ.get("CLAUDE_CODE_SESSION_ID", ""))[:8]
    text = lib.read_text(path(), "")
    hit = [(s, a, b) for s, a, b in sections(text) if s == sid]
    if not hit:
        print("no automatic section (session %s)" % (sid or "?"))
        return 0
    _, a, b = hit[0]
    lib.write_text(path(), text[:a] + text[b:])
    print("removed: [auto·%s] (%d chars) - the full section takes its place" % (sid, b - a))
    return 0


def main(argv):
    cmd = argv[0] if argv else ""
    if cmd == "write":
        write(argv)
        return 0
    if cmd == "clear":
        return clear(argv)
    if cmd == "list":
        for s, a, b in sections(lib.read_text(path(), "")):
            print("[auto·%s] %d chars" % (s, b - a))
        return 0
    print(__doc__)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
