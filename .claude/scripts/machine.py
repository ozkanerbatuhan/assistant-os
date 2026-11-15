"""Machine manifest: same memory, per-machine capabilities.

Each machine has `.claude/machines/<machine>.json` (committed, so every machine sees the others).
It records the OS, which tools are installed (probed), manual notes, skills switched off on this
machine and background jobs. SessionStart injects "this machine has / lacks" plus the other
machines' capabilities, so the assistant can say "that job belongs on the other machine".

  python machine.py probe      measure tools, write/update the manifest (manual fields are kept)
  python machine.py show       this machine's manifest + the session-start text
  python machine.py settings   build the `hooks` and `skillOverrides` sections of
                               .claude/settings.local.json from .claude/hooks.json (old file is
                               backed up to .claude/.state/)
  python machine.py setup      probe + settings (one command on a new machine)
  python machine.py check      is the manifest stale, do settings match hooks.json (for doctor)

settings.local.json is project-scoped: these hooks run ONLY when Claude Code is opened in this
folder. Only the hooks / skillOverrides / env keys are touched; everything else is preserved.
Extra tools to probe: `.claude/tools.json` -> {"mytool": {"commands": ["mytool"], "paths": ["C:/x/*.exe"]}}
"""
import glob
import json
import os
import shutil
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import lib  # noqa: E402

MACHINES_DIR = os.path.join(lib.CLAUDE_DIR, "machines")
HOOKS_FILE = os.path.join(lib.CLAUDE_DIR, "hooks.json")
MODULES_FILE = os.path.join(lib.CLAUDE_DIR, "modules.json")
TOOLS_FILE = os.path.join(lib.CLAUDE_DIR, "tools.json")
SETTINGS = os.path.join(lib.CLAUDE_DIR, "settings.local.json")
STALE_DAYS = 30

# tool -> (commands looked up on PATH, known install path globs)
TOOLS = {
    "git": (["git"], []),
    "gh": (["gh"], []),
    "node": (["node"], []),
    "uv": (["uv", "uvx"], []),
    "docker": (["docker"], []),
    "claude": (["claude"], []),
    "opencode": (["opencode", "opencode-cli"],
                 [os.path.join(os.environ.get("APPDATA", "") or "~", "ai.opencode.desktop", "cli", "*",
                               "opencode-cli.exe"),
                  os.path.expanduser("~/.opencode/bin/opencode")]),
    "mcp-hub": ([], [os.path.expanduser("~/.mcp-proxy/mcp.exe"), os.path.expanduser("~/.mcp-proxy/mcp")]),
}


def all_tools():
    t = dict(TOOLS)
    for k, v in (lib.read_json(TOOLS_FILE) or {}).items():
        if isinstance(v, dict):
            t[k] = (list(v.get("commands") or []), [os.path.expanduser(p) for p in v.get("paths") or []])
    return t


def skill_requires():
    """skill -> tools it needs, from modules.json (`requires_tools`) and tools.json (`skills`)."""
    req = {}
    for mod in (lib.read_json(MODULES_FILE).get("modules") or {}).values():
        for sk in mod.get("skills") or []:
            if mod.get("requires_tools"):
                req[sk] = list(mod["requires_tools"])
    for tool, v in (lib.read_json(TOOLS_FILE) or {}).items():
        for sk in (v.get("skills") or []) if isinstance(v, dict) else []:
            req.setdefault(sk, []).append(tool)
    return req


def path_for(machine=None):
    return os.path.join(MACHINES_DIR, "%s.json" % (machine or lib.machine_name()))


def current():
    return lib.read_json(path_for())


def others():
    out = []
    for p in sorted(glob.glob(os.path.join(MACHINES_DIR, "*.json"))):
        if os.path.basename(p)[:-5] != lib.machine_name():
            m = lib.read_json(p)
            if m:
                out.append(m)
    return out


def detect():
    found = {}
    for tool, (cmds, globs) in all_tools().items():
        found[tool] = bool(any(shutil.which(c) for c in cmds) or any(glob.glob(g) for g in globs))
    return found


def probe():
    import platform
    old = current()
    osn = lib.os_name()
    m = {
        "machine": lib.machine_name(),
        "hostname": platform.node(),
        "os": osn,
        "python": old.get("python") or python_cmd(),
        "probed": lib.today(),
        "tools": detect(),
        # manual fields survive a re-probe
        "tools_manual": old.get("tools_manual", {}),
        "notes": old.get("notes", []),
        "skills_off_manual": old.get("skills_off_manual", []),
        "session_start_jobs": old.get("session_start_jobs", []),
        "session_end_jobs": old.get("session_end_jobs", []),
    }
    lib.write_json(path_for(), m)
    return m


def python_cmd():
    """The command hooks will use. Prefer what is really on PATH on this machine."""
    order = ["python", "python3", "py"] if lib.os_name() == "windows" else ["python3", "python"]
    for c in order:
        if shutil.which(c):
            return c
    return order[0]


def tools_of(m):
    t = dict(m.get("tools") or {})
    t.update(m.get("tools_manual") or {})   # a manual correction beats the probe
    return t


def skills_off(m):
    t = tools_of(m)
    off = {s for s, need in skill_requires().items() if any(not t.get(n) for n in need)}
    off.update(m.get("skills_off_manual") or [])
    return sorted(off)


def line(m, short=False):
    t = tools_of(m)
    have = sorted(k for k, v in t.items() if v)
    miss = sorted(k for k, v in t.items() if not v)
    s = "%s (%s) — has: %s" % (m.get("machine", "?"), m.get("os", "?"), ", ".join(have) or "-")
    if not short:
        s += " · missing: %s" % (", ".join(miss) or "-")
    return s


def context():
    """SessionStart text. Without a manifest it says how to create one."""
    m = current()
    if not m:
        return ("[Machine] No manifest for this machine (%s). Run `python .claude/scripts/machine.py setup`: "
                "it probes tools and generates the hook settings." % lib.machine_name())
    out = ["[Machine] " + line(m)]
    off = skills_off(m)
    if off:
        out.append("Skills off on this machine (tool missing): %s. If such work comes up, leave it for "
                   "another machine and write a handover note." % ", ".join(off))
    if lib.enabled("workers") and tools_of(m).get("opencode"):
        out.append("Workers ready (opencode): give long reading / classifying / extraction / mechanical "
                   "conversion to `worker_task.py run` first, verify the answer, then `rate` it. "
                   "A Claude sub-agent comes last.")
    for n in (m.get("notes") or [])[:6]:
        out.append("- " + str(n))
    for o in others():
        out.append("Other machine: " + line(o, short=True))
    return "\n".join(out)


def hook_defs():
    return (lib.read_json(HOOKS_FILE).get("hooks")) or []


def build_hooks(m):
    py = m.get("python") or python_cmd()
    sep = "\\" if m.get("os") == "windows" else "/"
    out = {}
    for h in hook_defs():
        only = h.get("only_os")
        if only and m.get("os") not in only:
            continue
        cmd = '%s "$CLAUDE_PROJECT_DIR%s.claude%sscripts%s%s"' % (py, sep, sep, sep, h["script"])
        if h.get("args"):
            cmd += " " + h["args"]
        entry = {"type": "command", "command": cmd, "timeout": h.get("timeout", 10)}
        groups = out.setdefault(h["event"], [])
        matcher = h.get("matcher")
        grp = next((g for g in groups if g.get("matcher") == matcher), None)
        if grp is None:
            grp = {"hooks": []}
            if matcher:
                grp["matcher"] = matcher
            groups.append(grp)
        grp["hooks"].append(entry)
    return out


def apply_settings(dry=False):
    m = current()
    if not m:
        raise RuntimeError("no manifest: run `machine.py probe` first")
    raw = lib.read_text(SETTINGS, "")
    try:
        s = json.loads(raw) if raw else {}
    except ValueError:
        raise RuntimeError("settings.local.json is not valid JSON; fix or remove it")
    new = dict(s)
    new["hooks"] = build_hooks(m)
    env = dict(new.get("env") or {})
    env.setdefault("PYTHONIOENCODING", "utf-8")   # Windows consoles default to a legacy codepage
    env.setdefault("PYTHONUTF8", "1")
    new["env"] = env
    ov = dict(new.get("skillOverrides") or {})
    off = set(skills_off(m))
    for sk in set(skill_requires()) | off:
        if sk in off:
            ov[sk] = "off"
        elif ov.get(sk) == "off":
            del ov[sk]          # tool installed later -> the skill comes back
    if ov:
        new["skillOverrides"] = ov
    else:
        new.pop("skillOverrides", None)
    changed = json.dumps(new, sort_keys=True) != json.dumps(s, sort_keys=True)
    if changed and not dry:
        if raw:
            lib.write_text(os.path.join(lib.STATE_DIR, "settings.local.%s.bak.json"
                                        % time.strftime("%Y%m%d-%H%M%S")), raw)
        lib.write_json(SETTINGS, new)
    return changed, new


def check():
    """For doctor: problem lines (empty list = healthy)."""
    m = current()
    if not m:
        return ["no manifest: python .claude/scripts/machine.py setup"]
    problems = []
    try:
        age = (time.time() - time.mktime(time.strptime(m.get("probed", "2000-01-01"), "%Y-%m-%d"))) / 86400
        if age > STALE_DAYS:
            problems.append("manifest probed %d days ago: machine.py probe" % age)
    except ValueError:
        problems.append("manifest date unreadable")
    now = detect()
    drift = sorted(k for k in now if now[k] != (m.get("tools") or {}).get(k))
    if drift:
        problems.append("tool state changed (%s): machine.py setup" % ", ".join(drift))
    try:
        changed, _ = apply_settings(dry=True)
        if changed:
            problems.append("settings.local.json hooks differ from hooks.json: machine.py settings")
    except Exception as e:   # noqa: BLE001
        problems.append("settings could not be checked: %s" % e)
    return problems


def main(argv):
    cmd = argv[0] if argv else "show"
    if cmd not in ("probe", "setup", "settings", "show", "check"):
        print(__doc__)
        return 1
    if cmd in ("probe", "setup"):
        m = probe()
        print("manifest: %s" % os.path.relpath(path_for(), lib.ROOT))
        print(line(m))
    if cmd in ("settings", "setup"):
        changed, new = apply_settings()
        n = sum(len(g["hooks"]) for v in new["hooks"].values() for g in v)
        print("settings.local.json: %s (%d hooks, skills off: %s)" % (
            "updated" if changed else "already current", n,
            ", ".join(k for k, v in (new.get("skillOverrides") or {}).items() if v == "off") or "-"))
        if changed:
            print("New hooks take effect in the NEXT Claude Code session.")
    if cmd == "show":
        print(json.dumps(current(), ensure_ascii=False, indent=2))
        print()
        print(context())
    if cmd == "check":
        p = check()
        print("\n".join(p) if p else "machine: healthy")
        return 1 if p else 0
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
