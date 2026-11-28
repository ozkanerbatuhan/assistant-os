"""Area lesson indexes (PreToolUse hook on Read|Edit|Write).

Why: once there are a hundred lessons, one INDEX.md is too long to inject and too long to read.
Lessons that only matter in one field (PCB design, firmware, a client's drawings) are listed in an
area index, `memory/lessons/INDEX-<area>.md`. When a tool touches a file that belongs to that area,
the area index is injected ONCE per session, so the assistant sees the lessons it already paid for
right when it starts working there. INDEX.md keeps only the lessons that apply everywhere.

Areas are defined in `memory/lessons/areas.json`:
  {"areas": {"hardware": {"extensions": [".kicad_pcb", ".kicad_sch"],
                          "path_pattern": "pcb|kicad|datasheet",
                          "title": "PCB, KiCad, datasheets"}}}
The first matching area wins, so list specific areas first. Matching is case-insensitive on the
forward-slash path. Never blocks a tool; on any error it exits silently and records health.

  python area_lessons.py --path <file>     which area a path belongs to (manual check)
  python area_lessons.py list              areas, their index files and lesson counts
"""
import json
import os
import re
import sys
import unicodedata

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import lib  # noqa: E402

LIMIT = 7500  # leave room under the 10k per-hook cap
AREAS_FILE = os.path.join(lib.LESSONS_DIR, "areas.json")
SEEN_DIR = os.path.join(lib.STATE_DIR, "area-seen")


def areas():
    return (lib.read_json(AREAS_FILE).get("areas") or {})


def area_for(path):
    p = unicodedata.normalize("NFC", path).lower().replace("\\", "/")
    ext = os.path.splitext(p)[1]
    for name, spec in areas().items():
        exts = {e.lower() for e in spec.get("extensions") or []}
        pat = spec.get("path_pattern")
        try:
            hit = ext in exts or (pat and re.search(pat, p, flags=re.I))
        except re.error:
            hit = False
        if hit:
            return name
    return None


def index_path(name):
    spec = areas().get(name) or {}
    return os.path.join(lib.LESSONS_DIR, spec.get("index") or "INDEX-%s.md" % name)


def index_text(name):
    text = lib.read_text(index_path(name), "")
    if text.startswith("---"):
        end = text.find("\n---", 3)
        text = text[end + 4:] if end != -1 else text
    return text.strip()[:LIMIT]


def seen_path(session_id):
    safe = re.sub(r"[^A-Za-z0-9_-]", "", session_id or "none")[:64]
    return os.path.join(SEEN_DIR, safe + ".json")


def hook():
    data = lib.read_hook_input()
    path = (data.get("tool_input") or {}).get("file_path") or ""
    name = area_for(path) if path else None
    if not name:
        return
    sid = data.get("session_id")
    seen = set(lib.read_json(seen_path(sid), []) or []) if sid else set()
    if name in seen:
        return
    text = index_text(name)
    if not text:
        return
    if sid:
        lib.write_json(seen_path(sid), sorted(seen | {name}))
    lib.emit("PreToolUse", "[Area lessons: %s] The file you are touching belongs to this area. Lessons "
                           "already learned here (once per session); open the file of any line that "
                           "applies:\n\n%s" % (name, text))


def main(argv):
    if "--path" in argv:
        name = area_for(lib.arg(argv, "--path", ""))
        print(name or "(no area)", len(index_text(name)) if name else 0)
        return 0
    if argv and argv[0] == "list":
        for name, spec in areas().items():
            body = lib.read_text(index_path(name), "")
            n = len(re.findall(r"^- \[", body, flags=re.M))
            print("%-14s %-24s %3d lessons  %s" % (name, os.path.basename(index_path(name)), n,
                                                    spec.get("title", "")))
        return 0
    try:
        hook()
    except Exception as e:  # a hook never stops a tool
        lib.write_health("area_lessons", False, str(e)[:200])
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
