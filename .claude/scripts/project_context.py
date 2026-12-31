"""Project card: resolves the project from a touched path / command / message and injects that
project's card ONCE per session.

Why: the unit of the system used to be the keyword and the thread, not the project. Session-start
injection was the same for every job. The goal: an assistant that knows the projects, works the
way each project needs, and does not repeat that project's mistakes.

The card carries no copies; it is assembled LIVE from the sources (one truth, one file):
  registry     .claude/projects.json      (paths, aliases, skills, rules, lesson list, note, thread)
  status       the project note's frontmatter   (status)
  thread       memory/Threads.md                (the `> **Summary` line)
  recent work  log/work/                        (work_log.py records with --project)
  lessons      memory/lessons/                  (description line)

Hooks (once per project per session; never block, silent on error):
  python project_context.py tool      PreToolUse  (Read|Edit|Write|Bash|PowerShell|Grep|Glob)
  python project_context.py prompt    UserPromptSubmit (by alias)
By hand:
  python project_context.py --path "D:/code/app/src/main.c"
  python project_context.py --text "is the app build green"
  python project_context.py --card <project>
  python project_context.py list | check

projects.json:
  {"projects": {"myapp": {"title": "My App", "paths": ["D:/code/myapp", "notes/myapp"],
     "aliases": ["myapp", "my app"], "note": "notes/MyApp.md", "thread": "My App",
     "skills": ["deploy"], "rules": ["Run the tests before every commit."], "lessons": ["some-lesson"]}}}
"""
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import lib  # noqa: E402

REGISTRY = os.path.join(lib.CLAUDE_DIR, "projects.json")
SEEN_DIR = os.path.join(lib.STATE_DIR, "project-seen")
CARD_MAX = 3600


def registry():
    return lib.read_json(REGISTRY).get("projects") or {}


def norm(p):
    p = os.path.expanduser(str(p)).replace("\\", "/")
    if not re.match(r"^([A-Za-z]:)?/", p):
        p = os.path.join(lib.ROOT, p).replace("\\", "/")
    return os.path.normcase(os.path.normpath(p)).replace("\\", "/").rstrip("/")


def by_path(text):
    """Longest registered path that is a prefix of something in `text` wins."""
    hay = os.path.normcase(str(text)).replace("\\", "/")
    best, best_len = None, 0
    for name, p in registry().items():
        for path in p.get("paths") or []:
            n = norm(path)
            if n and len(n) > best_len and re.search(re.escape(n) + r"(?![\w-])", hay):
                best, best_len = name, len(n)
    return best


def by_alias(text):
    low = " " + re.sub(r"\s+", " ", str(text).lower()) + " "
    best, best_len = None, 0
    for name, p in registry().items():
        for a in [name] + list(p.get("aliases") or []):
            a = a.lower().strip()
            if len(a) >= 3 and len(a) > best_len and re.search(r"(?<![\w-])%s(?![\w-])" % re.escape(a), low):
                best, best_len = name, len(a)
    return best


def thread_summary(key):
    if not key:
        return ""
    text = lib.read_text(os.path.join(lib.MEMORY_DIR, "Threads.md"), "")
    for m in re.finditer(r"(?m)^### (.+)\n(> \*\*Summary[^\n]*)?", text):
        if key.lower() in m.group(1).lower() and m.group(2):
            return m.group(2)[2:].strip()
    return ""


def recent_work(name, title, n=3):
    try:
        import work_log
    except Exception:   # noqa: BLE001
        return []
    keys = {name.lower(), (title or "").lower()}
    out = []
    for when, meta, body, _ in work_log.records()[:200]:
        if meta.get("project", "").lower() in keys:
            out.append("- %s — %s" % (when.strftime("%m-%d"), body.split("\n", 1)[0][:220]))
            if len(out) >= n:
                break
    return out


def card(name):
    p = registry().get(name)
    if not p:
        return ""
    title = p.get("title") or name
    status = ""
    if p.get("note"):
        meta, _ = lib.frontmatter(lib.read_text(os.path.join(lib.ROOT, p["note"]), ""))
        status = meta.get("status", "")
    out = ["[Project] %s%s" % (title, " · status: " + status if status else "")]
    where = []
    if p.get("note"):
        where.append("Note: " + p["note"])
    if p.get("paths"):
        where.append("Paths: " + ", ".join(p["paths"][:4]))
    if where:
        out.append(" · ".join(where))
    if p.get("skills"):
        out.append("Skills (open without asking when the work fits): " + ", ".join(p["skills"]))
    if p.get("rules"):
        out.append("How to work in this project:")
        out += ["- " + r for r in p["rules"][:8]]
    s = thread_summary(p.get("thread") or title)
    if s:
        out.append("Thread: " + s[:700])
    work = recent_work(name, title)
    if work:
        out.append("Recent work (the agent's records, not verified facts):")
        out += work
    lessons = []
    for slug in p.get("lessons") or []:
        meta, _ = lib.frontmatter(lib.read_text(os.path.join(lib.LESSONS_DIR, slug + ".md"), ""))
        if meta:
            lessons.append("- %s — %s" % (slug, meta.get("description", "")[:160]))
    if lessons:
        out.append("Mistakes already made / decisions taken in this project (Read the lesson file for detail):")
        out += lessons
    return "\n".join(out)[:CARD_MAX]


def once(name, data):
    """True the first time this project is seen in this session."""
    path = lib.seen_path("project-seen", data)
    seen = lib.read_json(path)
    if not isinstance(seen, dict):
        seen = {}
    raw = seen.get("shown")
    shown = [x for x in raw if isinstance(x, str)] if isinstance(raw, list) else []
    if name in shown:
        return False
    seen["shown"] = shown + [name]
    seen["last"] = name
    lib.write_json(path, seen)
    return True


def hook(mode):
    data = lib.read_hook_input()
    if lib.already_invoked() or not registry():
        return
    if mode == "prompt":
        name = by_alias(data.get("prompt") or "")
        event = "UserPromptSubmit"
    else:
        ti = data.get("tool_input") or {}
        hay = " ".join(str(ti.get(k) or "") for k in ("file_path", "path", "command", "pattern"))
        name = by_path(hay + " " + str(data.get("cwd") or "")) if hay.strip() else None
        event = "PreToolUse"
    if name and once(name, data):
        lib.emit(event, card(name))


def check():
    problems = []
    for name, p in registry().items():
        if p.get("note") and not os.path.exists(os.path.join(lib.ROOT, p["note"])):
            problems.append("%s: note missing: %s" % (name, p["note"]))
        for slug in p.get("lessons") or []:
            if not os.path.exists(os.path.join(lib.LESSONS_DIR, slug + ".md")):
                problems.append("%s: lesson missing: %s" % (name, slug))
        if not p.get("paths") and not p.get("aliases"):
            problems.append("%s: no paths and no aliases - it can never be detected" % name)
    return problems


def main(argv):
    cmd = argv[0] if argv else ""
    if cmd in ("tool", "prompt"):
        return lib.safe_main("project-context", lambda: hook(cmd))
    if cmd == "list":
        for name, p in registry().items():
            print("%-20s %s" % (name, ", ".join((p.get("paths") or [])[:2])))
        return 0
    if cmd == "check":
        pr = check()
        print("\n".join(pr) if pr else "projects: healthy (%d)" % len(registry()))
        return 1 if pr else 0
    name = None
    if "--card" in argv:
        name = lib.arg(argv, "--card")
    elif "--path" in argv:
        name = by_path(lib.arg(argv, "--path"))
    elif "--text" in argv:
        name = by_alias(lib.arg(argv, "--text"))
    else:
        print(__doc__)
        return 1
    print(card(name) if name else "no project matched")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
