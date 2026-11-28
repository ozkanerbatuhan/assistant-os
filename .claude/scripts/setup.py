"""Installer. Everything it writes stays inside this folder (the one that holds `.claude/`).

  python setup.py status                     what is installed, which modules exist (JSON)
  python setup.py init --assistant NAME --user NAME [--language English] [--modules a,b,c]
                       [--layout flat|numbered]
                       [--detach]            first install: memory skeleton, CLAUDE.md, hooks
  python setup.py enable <module> [...]      turn modules on
  python setup.py disable <module> [...]     turn modules off (their notes and logs are kept)
  python setup.py apply                      regenerate hooks.json, skills and settings from
                                             installed.json (safe to re-run; update.py calls it)

What `init` does NOT do: it never touches ~/.claude, global settings or other projects. Hooks go
to .claude/settings.local.json, which Claude Code loads only when opened in this folder.
The `mcp-hub` module is the one exception and says so before it acts (see its skill).

--detach renames the git remote `origin` to `upstream`, so your private notes cannot be pushed
to the public template by accident. Add your own private remote as `origin` afterwards.
"""
import json
import os
import shutil
import subprocess
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import lib  # noqa: E402
import machine  # noqa: E402

MODULES_FILE = os.path.join(lib.CLAUDE_DIR, "modules.json")
MODULES_DIR = os.path.join(lib.CLAUDE_DIR, "modules")
TEMPLATES = os.path.join(lib.CLAUDE_DIR, "templates")
SKILLS_DIR = os.path.join(lib.CLAUDE_DIR, "skills")
HOOKS_FILE = os.path.join(lib.CLAUDE_DIR, "hooks.json")
VERSION_FILE = os.path.join(lib.CLAUDE_DIR, "VERSION")
CLAUDE_MD = os.path.join(lib.ROOT, "CLAUDE.md")
GITIGNORE_LINES = [".claude/settings.local.json", ".claude/.state/", "__pycache__/", "*.pyc", "private/"]


def registry():
    return lib.read_json(MODULES_FILE).get("modules") or {}


def version():
    return lib.read_text(VERSION_FILE, "0.0.0").strip()


def enabled_modules(cfg=None):
    cfg = cfg if cfg is not None else lib.config()
    reg = registry()
    on = [m for m, v in reg.items() if v.get("always")]
    on += [m for m in cfg.get("modules") or [] if m in reg and m not in on]
    return on


def status():
    cfg = lib.config()
    reg = registry()
    on = enabled_modules(cfg) if cfg else []
    tools = machine.detect()
    mods = []
    for name, v in reg.items():
        mods.append({"module": name, "title": v.get("title"), "summary": v.get("summary"),
                     "always": bool(v.get("always")), "enabled": name in on,
                     "skills": v.get("skills") or [],
                     "missing_tools": [t for t in v.get("requires_tools") or [] if not tools.get(t)],
                     "touches_outside_folder": v.get("touches_outside_folder")})
    return {"installed": bool(cfg), "version": version(), "installed_version": cfg.get("version"),
            "folder": lib.ROOT, "assistant": cfg.get("assistant_name"), "user": cfg.get("user_name"),
            "language": cfg.get("language"), "modules": mods}


def render(text, cfg):
    for k, v in (("ASSISTANT", cfg.get("assistant_name") or "Assistant"),
                 ("USER", cfg.get("user_name") or "the user"),
                 ("LANGUAGE", cfg.get("language") or "English"),
                 ("DATE", lib.today()), ("VERSION", version())):
        text = text.replace("{{%s}}" % k, v)
    return text


def copy_skeleton(cfg):
    """templates/root/** -> ROOT/**, never overwriting a file that already exists."""
    made = []
    src_root = os.path.join(TEMPLATES, "root")
    for base, _, files in os.walk(src_root):
        for f in files:
            src = os.path.join(base, f)
            rel = os.path.relpath(src, src_root)
            dst = os.path.join(lib.ROOT, rel)
            if os.path.exists(dst):
                continue
            lib.write_text(dst, render(lib.read_text(src), cfg))
            made.append(rel.replace("\\", "/"))
    return made


def write_claude_md(cfg, force=False):
    """Generated once. Afterwards CLAUDE.md belongs to the user; only the module list block
    between the markers is refreshed."""
    tmpl = render(lib.read_text(os.path.join(TEMPLATES, "CLAUDE.md.tmpl")), cfg)
    block = module_block(cfg)
    start, end = "<!-- modules:start -->", "<!-- modules:end -->"
    current = lib.read_text(CLAUDE_MD, "")
    if current and start in current and end in current and not force:
        new = current[:current.index(start) + len(start)] + "\n" + block + "\n" + current[current.index(end):]
    else:
        if current and "assistant-os:bootstrap" not in current:
            lib.write_text(os.path.join(lib.STATE_DIR, "CLAUDE.%s.bak.md" % time.strftime("%Y%m%d-%H%M%S")),
                           current)
        new = tmpl.replace("{{MODULES}}", block)
    if new != current:
        lib.write_text(CLAUDE_MD, new)


def module_block(cfg):
    reg = registry()
    lines = []
    for m in enabled_modules(cfg):
        doc = os.path.join(MODULES_DIR, m, "CLAUDE.md")
        if os.path.exists(doc):
            lines.append(render(lib.read_text(doc).strip(), cfg))
        else:
            lines.append("- **%s** — %s" % (reg[m].get("title", m), reg[m].get("summary", "")))
    return "\n".join(lines)


def write_hooks(cfg):
    reg = registry()
    hooks = []
    for m in enabled_modules(cfg):
        for h in reg[m].get("hooks") or []:
            hooks.append(dict(h, module=m))
    lib.write_json(HOOKS_FILE, {
        "_comment": "GENERATED by setup.py from modules.json + installed.json. Do not edit: "
                    "change modules with `setup.py enable/disable`. Your own hooks go in "
                    ".claude/hooks.local.json (same format) and are appended.",
        "hooks": hooks + (lib.read_json(os.path.join(lib.CLAUDE_DIR, "hooks.local.json")).get("hooks") or [])})
    return len(hooks)


def sync_skills(cfg):
    """Copy skills of enabled modules into .claude/skills; remove the ones we installed earlier
    whose module is now off. Skills the user wrote themselves are never touched."""
    reg = registry()
    want = {}
    for m in enabled_modules(cfg):
        for sk in reg[m].get("skills") or []:
            want[sk] = os.path.join(MODULES_DIR, m, "skills", sk)
    ours = set(cfg.get("skills_installed") or [])
    for sk in sorted(ours - set(want)):
        shutil.rmtree(os.path.join(SKILLS_DIR, sk), ignore_errors=True)
    done = []
    for sk, src in sorted(want.items()):
        if not os.path.isdir(src):
            continue
        dst = os.path.join(SKILLS_DIR, sk)
        if os.path.isdir(dst) and sk not in ours and sk != "setup":
            continue      # a user skill with the same name wins
        shutil.rmtree(dst, ignore_errors=True)
        shutil.copytree(src, dst)
        for base, _, files in os.walk(dst):
            for f in files:
                if f.endswith(".md"):
                    p = os.path.join(base, f)
                    lib.write_text(p, render(lib.read_text(p), cfg))
        done.append(sk)
    cfg["skills_installed"] = done
    return done


def ensure_gitignore():
    path = os.path.join(lib.ROOT, ".gitignore")
    have = lib.read_text(path, "").splitlines()
    add = [l for l in GITIGNORE_LINES if l not in have]
    if add:
        lib.write_text(path, "\n".join(have + add).strip("\n") + "\n")


def git(*args):
    try:
        r = subprocess.run(["git"] + list(args), cwd=lib.ROOT, capture_output=True, timeout=20,
                           encoding="utf-8", errors="replace", creationflags=lib.NO_WINDOW)
        return r.returncode, (r.stdout or "").strip()
    except (OSError, subprocess.TimeoutExpired):
        return 1, ""


def detach():
    """origin -> upstream, so private notes are not pushed to the public template."""
    rc, remotes = git("remote")
    names = remotes.split()
    if rc != 0 or "origin" not in names:
        return "no git remote `origin`; nothing to detach"
    if "upstream" in names:
        return "remote `upstream` already exists; left as is"
    rc, _ = git("remote", "rename", "origin", "upstream")
    return "remote origin renamed to upstream" if rc == 0 else "could not rename remote origin"


def apply(cfg=None):
    cfg = dict(cfg if cfg is not None else lib.config())
    if not cfg:
        raise SystemExit("not installed yet: run `setup.py init` (or the setup skill)")
    cfg["modules"] = [m for m in enabled_modules(cfg) if not registry()[m].get("always")]
    cfg["version"] = version()
    n = write_hooks(cfg)
    skills = sync_skills(cfg)
    write_claude_md(cfg)
    ensure_gitignore()
    lib.write_json(lib.INSTALLED, cfg)
    machine.probe()
    changed, _ = machine.apply_settings()
    return {"modules": enabled_modules(cfg), "hooks": n, "skills": skills, "settings_changed": changed}


# Optional folder layouts inside notes/. "flat" = organise freely. "numbered" = the layout the
# original private brain grew into: a number prefix keeps the order stable in every file browser.
LAYOUTS = {
    "flat": [],
    "numbered": [
        ("100-Command-Center", "Dashboard and the overview page. Start here."),
        ("200-Goals", "Goals, OKRs, vision, big decisions: where we are going."),
        ("300-Projects", "One folder per project."),
        ("500-Knowledge", "Knowledge by field (one note per topic). Research answers land here as drafts."),
        ("600-Arsenal", "Tools, contacts, suppliers, resources."),
        ("700-Body", "Health, training, nutrition."),
        ("800-Mind", "Reflections, principles, loose thoughts. Fills up organically."),
        ("900-Archive", "Finished or dead work. Moved here, never deleted."),
    ],
}


def make_layout(layout):
    made = []
    for name, purpose in LAYOUTS.get(layout) or []:
        readme = os.path.join(lib.NOTES_DIR, name, "README.md")
        if not os.path.exists(readme):
            lib.write_text(readme, "# %s\n\n%s\n\nSensitive material (finance, IDs, keys) does not go "
                                   "here: it goes to `private/`, which is never searched or injected.\n"
                           % (name, purpose))
            made.append("notes/%s/README.md" % name)
    return made


def init(argv):
    old = lib.config()
    cfg = dict(old)
    cfg["assistant_name"] = lib.arg(argv, "--assistant", old.get("assistant_name") or "Assistant")
    cfg["user_name"] = lib.arg(argv, "--user", old.get("user_name") or "the user")
    cfg["language"] = lib.arg(argv, "--language", old.get("language") or "English")
    mods = lib.arg(argv, "--modules")
    if mods is not None:
        unknown = [m for m in mods.split(",") if m.strip() and m.strip() not in registry()]
        if unknown:
            raise SystemExit("unknown module(s): %s" % ", ".join(unknown))
        cfg["modules"] = [m.strip() for m in mods.split(",") if m.strip()]
    cfg.setdefault("installed", lib.today())
    cfg.setdefault("upstream", lib.read_json(os.path.join(lib.CLAUDE_DIR, "upstream.json")).get("repo"))
    layout = lib.arg(argv, "--layout", old.get("layout") or "flat")
    if layout not in LAYOUTS:
        raise SystemExit("unknown layout: %s (known: %s)" % (layout, ", ".join(sorted(LAYOUTS))))
    cfg["layout"] = layout
    made = copy_skeleton(cfg) + make_layout(layout)
    result = apply(cfg)
    result["created"] = made
    if "--detach" in argv:
        result["git"] = detach()
    return result


def toggle(names, on):
    cfg = dict(lib.config())
    reg = registry()
    mods = list(cfg.get("modules") or [])
    for n in names:
        if n not in reg:
            raise SystemExit("unknown module: %s" % n)
        if reg[n].get("always"):
            continue
        if on and n not in mods:
            mods.append(n)
        if not on and n in mods:
            mods.remove(n)
    cfg["modules"] = mods
    return apply(cfg)


def main(argv):
    cmd = argv[0] if argv else "status"
    if cmd == "status":
        out = status()
    elif cmd == "init":
        out = init(argv[1:])
    elif cmd == "apply":
        out = apply()
    elif cmd in ("enable", "disable"):
        out = toggle(argv[1:], cmd == "enable")
    else:
        print(__doc__)
        return 1
    print(json.dumps(out, ensure_ascii=False, indent=2))
    if cmd != "status" and out.get("settings_changed"):
        print("\nHooks changed. Open a NEW Claude Code session in this folder for them to take effect.")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
