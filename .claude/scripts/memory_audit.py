"""Memory auditor: lists conflicting / overlapping / orphaned memory notes. Does not call a model,
CHANGES NOTHING - only produces a candidate list; the merge decision belongs to the user
(see the memory lesson one-truth-one-file). The weekly-review skill runs this.

What it finds:
- similar pair    : two lessons with high word overlap in title+description+body start (same topic, two files)
- correction trace: lesson whose title contains FIX / INVALID / wrong / cancelled (is the old version still separate?)
- orphan          : lesson with no line in INDEX.md
- broken line     : line in the index whose file does not exist
- stale project   : type: project, unchanged for 21+ days (status note may be stale)
Usage: python memory_audit.py [--threshold 0.30]
"""
import argparse
import itertools
import os
import re
import sys
import time

import lib
import recall

CORRECTION_MARK = re.compile(r"^\W*(FIX|CORRECTION|INVALID|CANCELLED|OLD DECISION)")  # UPPERCASE = marker, not "Correction regression"
LINK_RE = re.compile(r"\[([^\]]+)\]\(([^)]+)\.md\)")


def _lesson_files():
    """{slug: path} for every lesson file in lib.LESSONS_DIR, excluding INDEX.md."""
    out = {}
    try:
        names = os.listdir(lib.LESSONS_DIR)
    except OSError:
        return out
    for name in sorted(names):
        if name.endswith(".md") and name != "INDEX.md":
            out[name[:-3]] = os.path.join(lib.LESSONS_DIR, name)
    return out


def read_lessons():
    lessons = {}
    # one folder: every lesson file is counted, otherwise an index line looks "broken"
    for slug, p in sorted(_lesson_files().items()):
        text = lib.read_text(p)
        meta, body = recall.front(text)
        type_match = re.search(r"^\s+type:\s*(\w+)", text[:600], re.M)
        lessons[slug] = {
            "title": meta.get("name", slug), "desc": meta.get("description", ""),
            "type": type_match.group(1) if type_match else meta.get("type", ""),
            "tokens": set(recall.tokens(meta.get("description", "") + " " + body[:800])),
            "mtime": os.path.getmtime(p),
        }
    return lessons


def index_links():
    """{slug: title in the index} - INDEX.md"""
    out = {}
    path = os.path.join(lib.LESSONS_DIR, "INDEX.md")
    for title, slug in LINK_RE.findall(lib.read_text(path, "")):
        out.setdefault(slug, title)
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--threshold", type=float, default=0.22)
    a = ap.parse_args()
    if not os.path.isdir(lib.LESSONS_DIR):
        print("lesson folder does not exist")
        return 1
    lessons = read_lessons()
    links = index_links()

    pairs = []
    for x, y in itertools.combinations(lessons, 2):
        A, B = lessons[x]["tokens"], lessons[y]["tokens"]
        if len(A) < 8 or len(B) < 8:
            continue
        j = len(A & B) / len(A | B)
        if j >= a.threshold:
            pairs.append((j, x, y))
    pairs.sort(reverse=True)

    print("# Memory audit (%d lessons)\n" % len(lessons))
    print("## Similar pairs (same topic may be two files) — threshold %.2f" % a.threshold)
    for j, x, y in pairs[:20]:
        print("- %.2f  %s  <->  %s" % (j, x, y))
    if not pairs:
        print("- none")

    print("\n## Lessons carrying a correction trace (is the old version in a separate file?)")
    corrections = [k for k, v in lessons.items() if CORRECTION_MARK.search(v["desc"]) or CORRECTION_MARK.search(links.get(k, ""))]
    for k in corrections:
        print("- %s — %s" % (k, lessons[k]["desc"][:110]))
    if not corrections:
        print("- none")

    print("\n## Orphans (no line in any index)")
    orphans = sorted(set(lessons) - set(links))
    print("\n".join("- %s" % k for k in orphans) or "- none")

    print("\n## Broken index line (file does not exist)")
    broken = sorted(slug for slug in links if slug not in lessons)
    print("\n".join("- %s" % k for k in broken) or "- none")

    print("\n## Stale project notes (type: project, unchanged for 21+ days)")
    cutoff = time.time() - 21 * 86400
    stale = sorted((v["mtime"], k) for k, v in lessons.items() if v["type"] == "project" and v["mtime"] < cutoff)
    for t, k in stale:
        print("- %s (%s)" % (k, time.strftime("%d.%m", time.localtime(t))))
    if not stale:
        print("- none")

    print("\n## Schema (14 Nov 2026: required fields + validity)")
    problems = schema_problems(lessons)
    print("\n".join("- %s" % s for s in problems) or "- none")
    return 0


# Lesson schema. Required: name, description, metadata.type. Optional (under metadata):
#   supersedes: <slug>     this lesson replaced that lesson -> the old one should be deleted
#   valid_to: YYYY-MM-DD   not valid after this date (temporary state, campaign, version)
#   review_at: YYYY-MM-DD  look again on this date (verify or delete)
#   machines: [machine]    valid only on this machine(s) (path, tool, install)
FIELDS = {k: re.compile(r"(?m)^\s*%s:\s*(.+?)\s*$" % k) for k in
          ("supersedes", "valid_to", "review_at", "machines", "type", "name", "description")}
TYPES = ("user", "feedback", "project", "reference", "memory")


def schema_fields(text):
    fm = text[3:text.find("\n---", 3)] if text.startswith("---") and "\n---" in text[3:] else ""
    out = {}
    for k, rx in FIELDS.items():
        m = rx.search(fm)
        if m:
            out[k] = m.group(1).strip().strip('"\'')
    return out, bool(fm)


def schema_problems(lessons):
    today = time.strftime("%Y-%m-%d")
    problems = []
    for slug, p in sorted(_lesson_files().items()):
        try:
            a, has_fm = schema_fields(lib.read_text(p))
        except (OSError, UnicodeDecodeError):
            problems.append("%s: could not be read" % slug)
            continue
        if not has_fm:
            problems.append("%s: no frontmatter" % slug)
            continue
        missing = [k for k in ("name", "description", "type") if not a.get(k)]
        if missing:
            problems.append("%s: missing field %s" % (slug, ", ".join(missing)))
        if a.get("type") and a["type"] not in TYPES:
            problems.append("%s: unknown type '%s'" % (slug, a["type"]))
        for k in ("valid_to", "review_at"):
            v = a.get(k)
            if v and not re.match(r"^\d{4}-\d{2}-\d{2}$", v):
                problems.append("%s: %s is not a date (%s)" % (slug, k, v))
        if a.get("valid_to") and a["valid_to"] < today:
            problems.append("%s: expired (valid_to %s) - delete or update" % (slug, a["valid_to"]))
        if a.get("review_at") and a["review_at"] <= today:
            problems.append("%s: review due (review_at %s)" % (slug, a["review_at"]))
        old = a.get("supersedes")
        if old and old in lessons:
            problems.append("%s: superseded '%s' but the old one still exists - delete" % (slug, old))
    return problems


if __name__ == "__main__":
    sys.exit(main())
