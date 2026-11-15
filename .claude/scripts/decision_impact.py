"""Decision network: which notes does a decision affect, and did they go stale after it?

A decision is a line containing `**Decision:**` or `**Decision (topic):**` anywhere in the folder.
It can name the notes it affects at the end of the line:  `· affects: [[Note A]], [[Note B]]`
or a note can declare it in frontmatter:                   `affects: [[Note A]], [[Note B]]`

  python decision_impact.py check [--days 7]   decisions of the last N days whose affected notes
                                               were NOT modified since -> those notes may be stale
  python decision_impact.py list [--days 30]   recent decisions, newest first
  python decision_impact.py who "<note name>"  decisions that affect a note

The date of a decision: an ISO date inside the line, else the note's `modified`/`created`, else mtime.
Struck-through (`~~...~~`) decisions are superseded and ignored. Code spans are ignored, so an
example of the syntax inside backticks is not counted.
"""
import datetime as dt
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import lib  # noqa: E402

SKIP_PARTS = {".git", ".claude", ".obsidian", "node_modules", "log", "archive", "private", "lessons"}
DECISION_RE = re.compile(r"\*\*Decision(?: \(([^)]*)\))?:\*\*")
LINK_RE = re.compile(r"\[\[([^\]|#]+)(?:#[^\]|]*)?(?:\|[^\]]*)?\]\]")
AFFECTS_INLINE = re.compile(r"affects:\s*(.+)$", re.I)
ISO_DATE = re.compile(r"(20\d\d)-(\d\d)-(\d\d)")
CODE_SPAN = re.compile(r"`[^`]*`")


def iter_notes():
    for dp, dn, fn in os.walk(lib.ROOT):
        dn[:] = [d for d in dn if d not in SKIP_PARTS and not d.startswith(".")]
        for f in fn:
            if f.endswith(".md"):
                yield os.path.join(dp, f)


def parse_date(s):
    m = ISO_DATE.search(s or "")
    if not m:
        return None
    try:
        return dt.date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
    except ValueError:
        return None


def note_date(path, meta):
    return (parse_date(meta.get("modified", "")) or parse_date(meta.get("created", ""))
            or dt.date.fromtimestamp(os.path.getmtime(path)))


def collect():
    """(decisions, index). decision = {date, topic, text, path, affects}; index: note name -> (path, date)."""
    decisions, index = [], {}
    for p in iter_notes():
        text = lib.read_text(p, "")
        meta, body = lib.frontmatter(text)
        nd = note_date(p, meta)
        index[os.path.basename(p)[:-3].lower()] = (p, nd)
        fm_affects = LINK_RE.findall(meta.get("affects", ""))
        in_code = False
        for line in body.split("\n"):
            if line.strip().startswith("```"):
                in_code = not in_code
                continue
            if in_code:
                continue
            clean = CODE_SPAN.sub("", line)
            m = DECISION_RE.search(clean)
            if not m or "~~" in clean[:m.start() + 4] or clean.strip().startswith("- ~~"):
                continue
            aff = AFFECTS_INLINE.search(clean)
            affects = LINK_RE.findall(aff.group(1)) if aff else []
            decisions.append({"date": parse_date(clean[m.end():]) or nd, "topic": m.group(1) or "",
                              "text": clean.strip().lstrip("-* ")[:240], "path": p,
                              "affects": sorted(set(affects + fm_affects))})
    decisions.sort(key=lambda d: d["date"], reverse=True)
    return decisions, index


def rel(p):
    return os.path.relpath(p, lib.ROOT).replace("\\", "/")


def recent(decisions, days):
    since = dt.date.today() - dt.timedelta(days=days)
    seen, out = set(), []
    for d in decisions:
        if d["date"] >= since and d["text"] not in seen:   # Decisions.md holds a copy of each line
            seen.add(d["text"])
            out.append(d)
    return out


def cmd_check(days, decisions, index):
    stale = 0
    for d in recent(decisions, days):
        for name in d["affects"]:
            hit = index.get(name.strip().lower())
            if not hit:
                print("MISSING  [[%s]] named by: %s" % (name, d["text"][:100]))
                stale += 1
            elif hit[1] < d["date"]:
                print("STALE    %s (modified %s) < decision %s: %s" % (rel(hit[0]), hit[1], d["date"], d["text"][:100]))
                stale += 1
    print("%d linked note(s) may be stale" % stale if stale else "decision network: linked notes are current")
    return 1 if stale else 0


def main(argv):
    cmd = argv[0] if argv else "check"
    decisions, index = collect()
    days = int(lib.arg(argv, "--days", 7 if cmd == "check" else 30))
    if cmd == "check":
        return cmd_check(days, decisions, index)
    if cmd == "list":
        for d in recent(decisions, days):
            print("%s  %s  (%s)%s" % (d["date"], d["text"][:150], rel(d["path"]),
                                      "  -> " + ", ".join(d["affects"]) if d["affects"] else ""))
        return 0
    if cmd == "who" and len(argv) > 1:
        name = argv[1].strip().lower()
        for d in decisions:
            if name in [a.strip().lower() for a in d["affects"]]:
                print("%s  %s  (%s)" % (d["date"], d["text"][:150], rel(d["path"])))
        return 0
    print(__doc__)
    return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
