"""Mechanical part of closing a session. The content (what happened, where we stopped) is
written by the assistant; this script measures, archives and collects decisions.
The session-close skill calls it.

  python session_close.py status            sizes, stale summaries, was memory written lately
  python session_close.py archive           DRY RUN: shows what would move
  python session_close.py archive --apply   moves the overflow of Last-Session + Threads to memory/archive/

Archiving rules (limits: Last-Session 6K, Threads 15K; override in installed.json -> "archive_limits"):
- Last-Session: the newest "## [X]" sections stay until the limit is full (at least 2); older ones
  are PREPENDED to memory/archive/Last-Session-<YYYY-MM>.md (the archive is newest-first too).
- Threads: the body of "## Closed Threads" goes to archive/Threads-Closed.md; an active thread
  longer than THREAD_MAX keeps heading + summary + its first THREAD_KEEP characters, the rest goes
  to archive/Threads-<slug>-history.md and a link is left behind.
  Assumption: a thread body is written newest-first. Look at the dry run before applying.
- `**Decision...:**` lines in moved text are also copied to memory/Decisions.md. A
  `**Decision (topic):**` line strikes through the older decision with the same topic.
Nothing is deleted or summarised: everything that moves is in memory/archive/ verbatim, and
archive files carry `visibility: private` so recall does not bring superseded text back.
"""
import os
import re
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import lib  # noqa: E402

LIMITS = {"Last-Session.md": 6000, "Threads.md": 15000}
THREAD_MAX = 4500
THREAD_KEEP = 2500
STALE_DAYS = 21
DECISION_RE = re.compile(r"^\s*(?:[-*]\s+)?\*\*Decision[^*\n]{0,60}:\*\*")
TOPIC_RE = re.compile(r"\*\*Decision \(([^)\n]{1,60})\):\*\*")
SECTION_RE = re.compile(r"(?m)^## \[")
SUMMARY_DATE = re.compile(r"Summary \((\d{4}-\d{2}-\d{2})")


def limit(name):
    return int((lib.config().get("archive_limits") or {}).get(name, LIMITS[name]))


def mem(name):
    return os.path.join(lib.MEMORY_DIR, name)


def split_front(text):
    if text.startswith("---"):
        end = text.find("\n---", 3)
        if end != -1:
            nl = text.find("\n", end + 4)
            cut = len(text) if nl == -1 else nl + 1
            return text[:cut], text[cut:]
    return "", text


def prepend_archive(name, title, block):
    path = os.path.join(lib.ARCHIVE_DIR, name)
    old = lib.read_text(path, "")
    if not old:
        old = ("---\ntitle: %s\ncreated: %s\ntype: archive\nvisibility: private\n---\n\n# %s\n\n"
               % (title, lib.today(), title))
    head, body = split_front(old)
    m = re.search(r"(?m)^# .*\n\n?", body)
    pos = m.end() if m else 0
    lib.write_text(path, head + body[:pos] + block.rstrip("\n") + "\n\n" + body[pos:])
    return path


def decision_lines(text):
    return [l.strip().lstrip("-* ").strip() for l in text.split("\n") if DECISION_RE.match(l)]


def record_decisions(text, source):
    """Copy decision lines to Decisions.md (newest first); strike an older one with the same topic."""
    lines = decision_lines(text)
    if not lines:
        return 0
    path = mem("Decisions.md")
    cur = lib.read_text(path, "---\ntitle: Decisions\n---\n\n# Decisions\n")
    added = 0
    for line in lines:
        if line in cur:
            continue
        t = TOPIC_RE.search(line)
        if t:
            pat = re.compile(r"(?m)^- (\*\*Decision \(%s\):\*\*.*)$" % re.escape(t.group(1)))
            cur = pat.sub(lambda m: "- ~~%s~~" % m.group(1), cur)
        entry = "- %s  _(%s, %s)_\n" % (line, source, lib.today())
        marker = "<!-- entries are appended below, newest first -->"
        if marker in cur:
            cur = cur.replace(marker, marker + "\n" + entry.rstrip("\n"), 1)
        else:
            cur = cur.rstrip("\n") + "\n" + entry
        added += 1
    if added:
        lib.write_text(path, cur)
    return added


def bridge_plan(text):
    """(head, keep sections, move sections)."""
    _, body = split_front(text)
    starts = [m.start() for m in SECTION_RE.finditer(body)]
    if not starts:
        return body, [], []
    sections = [body[a:b] for a, b in zip(starts, starts[1:] + [len(body)])]
    keep, used = [], 0
    for s in sections:
        if len(keep) >= 2 and used + len(s) > limit("Last-Session.md"):
            break
        keep.append(s)
        used += len(s)
    return body[:starts[0]], keep, sections[len(keep):]


def archive_bridge(apply):
    path = mem("Last-Session.md")
    text = lib.read_text(path, "")
    front, _ = split_front(text)
    pre, keep, move = bridge_plan(text)
    if not move:
        print("Last-Session: nothing to archive (%d chars, limit %d)" % (len(text), limit("Last-Session.md")))
        return
    for s in move:
        print("Last-Session -> archive: %s (%d chars)" % (s.split("\n", 1)[0][:90], len(s)))
    if not apply:
        return
    block = "".join(move)
    arch = prepend_archive("Last-Session-%s.md" % lib.month(), "Last-Session archive " + lib.month(), block)
    n = record_decisions(block, "Last-Session")
    lib.write_text(path, front + pre + "".join(keep))
    print("moved %d sections to %s; %d decision(s) copied to Decisions.md"
          % (len(move), os.path.relpath(arch, lib.ROOT).replace("\\", "/"), n))


def slug(title):
    import unicodedata
    s = unicodedata.normalize("NFKD", title.replace("Thread:", ""))
    s = "".join(c for c in s if not unicodedata.combining(c))
    return re.sub(r"[^A-Za-z0-9]+", "-", s).strip("-")[:40] or "thread"


def archive_threads(apply):
    path = mem("Threads.md")
    text = lib.read_text(path, "")
    if not text:
        return
    changed = False
    m = re.search(r"(?ms)^## Closed Threads[^\n]*\n(.*?)(?=^## |\Z)", text)
    if m and m.group(1).strip():
        print("Threads -> archive: Closed Threads body (%d chars)" % len(m.group(1)))
        if apply:
            prepend_archive("Threads-Closed.md", "Closed threads", m.group(1))
            record_decisions(m.group(1), "Threads")
            text = text[:m.start(1)] + "\n" + text[m.end(1):]
            changed = True
    am = re.search(r"(?ms)^## Active.*?\n(.*?)(?=^## |\Z)", text)
    if am:
        blocks = re.split(r"(?m)(?=^### )", am.group(1))
        out = []
        for b in blocks:
            if not b.startswith("### ") or len(b) <= THREAD_MAX:
                out.append(b)
                continue
            lines = b.split("\n")
            head_n = 1 + sum(1 for l in lines[1:4] if l.startswith("> **Summary"))
            head, body = "\n".join(lines[:head_n]) + "\n", "\n".join(lines[head_n:])
            cut = body.rfind("\n\n", 0, THREAD_KEEP)
            cut = cut if cut > 0 else THREAD_KEEP
            keep, move = body[:cut], body[cut:]
            name = "Threads-%s-history" % slug(lines[0][4:])
            print("Threads -> archive: %s (%d of %d chars); first moved line: %s"
                  % (lines[0][4:60], len(move), len(b), move.strip().split("\n", 1)[0][:70]))
            if apply:
                prepend_archive(name + ".md", lines[0][4:] + " - history", move.strip("\n"))
                record_decisions(move, "Threads")
                link = "*Older entries: [[%s]] (memory/archive/).*" % name
                keep = keep.rstrip("\n") + ("" if link in keep else "\n\n" + link) + "\n\n"
                out.append(head + keep)
                changed = True
            else:
                out.append(b)
        if changed:
            text = text[:am.start(1)] + "".join(out) + text[am.end(1):]
    if changed:
        lib.write_text(path, text)
        print("Threads.md rewritten (%d chars)" % len(text))
    elif not (m and m.group(1).strip()):
        print("Threads: nothing to archive (%d chars, limit %d)" % (len(text), limit("Threads.md")))


def status():
    for name in ("Last-Session.md", "Threads.md"):
        n = len(lib.read_text(mem(name), ""))
        print("%-16s %6d / %d chars%s" % (name, n, limit(name), "  <- over: archive --apply" if n > limit(name) else ""))
    try:
        age = (time.time() - os.path.getmtime(mem("Last-Session.md"))) / 60
        print("Last-Session written %d min ago" % age)
    except OSError:
        print("Last-Session.md is missing")
    now = time.time()
    for m in re.finditer(r"(?m)^### (.+)\n((?:> \*\*Summary[^\n]*\n)?)", lib.read_text(mem("Threads.md"), "")):
        d = SUMMARY_DATE.search(m.group(2))
        if not d:
            print("thread without a Summary line: %s" % m.group(1)[:70])
            continue
        try:
            days = (now - time.mktime(time.strptime(d.group(1), "%Y-%m-%d"))) / 86400
        except ValueError:
            continue
        if days > STALE_DAYS:
            print("stale summary (%d days): %s" % (days, m.group(1)[:70]))
    return 0


def main(argv):
    cmd = argv[0] if argv else "status"
    if cmd == "status":
        return status()
    if cmd == "archive":
        apply = "--apply" in argv
        archive_bridge(apply)
        archive_threads(apply)
        if not apply:
            print("\n(dry run - add --apply to move)")
        return 0
    print(__doc__)
    return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
