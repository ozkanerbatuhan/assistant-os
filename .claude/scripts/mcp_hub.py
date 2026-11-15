"""MCP hub: put rarely used MCP servers behind ONE local proxy (avelino/mcp, MIT) that starts each
server on its first call and shuts it down when idle. Every Claude Code terminal then shares one
backend instead of starting its own copy of every server.

THIS IS THE ONE SCRIPT THAT WORKS OUTSIDE THE PROJECT FOLDER. It touches:
  ~/.mcp-proxy/                the proxy binary, its log, the list of servers it took over (for undo)
  ~/.config/mcp/servers.json   the proxy's server list
  ~/.claude.json               your global Claude Code config (backed up before every change)
  autostart entry              Startup folder (Windows) / LaunchAgent (macOS) / systemd user unit (Linux)
Nothing changes without --apply. Every command prints what it will do first.

  python mcp_hub.py status                     binary, proxy running?, servers behind the hub
  python mcp_hub.py plan                       your global MCP servers + 30-day usage + recommendation
  python mcp_hub.py install [--apply] [--tag T]   download the proxy binary from GitHub releases
  python mcp_hub.py move <server> [...] [--apply] move servers behind the hub, add the `hub` entry
  python mcp_hub.py start                      start the proxy now (detached)
  python mcp_hub.py autostart [--remove] [--apply]   start the proxy at login
  python mcp_hub.py restore [<server> ...] [--apply] undo `move` (all servers if none named)

After `move`, tools are named mcp__hub__<server>__<tool>. Restart Claude Code to see them.
Rule of thumb (measured): remote HTTP server -> keep direct (no local process to save);
>= 300 calls in 30 days -> keep direct (used in almost every session); everything else -> hub.

Windows note: releases up to v0.7.0 could not spawn npx/uvx (.cmd shims). The fix was merged
upstream on 2026-11-09; use a release newer than that (install picks the newest release,
pre-releases included, on Windows).
"""
import hashlib
import json
import os
import platform
import shutil
import subprocess
import sys
import time
import urllib.request

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import lib  # noqa: E402

HOME = os.path.expanduser("~")
PROXY_DIR = os.path.join(HOME, ".mcp-proxy")
BIN = os.path.join(PROXY_DIR, "mcp.exe" if os.name == "nt" else "mcp")
SERVERS = os.path.join(HOME, ".config", "mcp", "servers.json")
CLAUDE_JSON = os.path.join(HOME, ".claude.json")
REMOVED = os.path.join(PROXY_DIR, "removed-servers.json")
LOGFILE = os.path.join(PROXY_DIR, "serve.log")
ADDR = "127.0.0.1:8765"
HUB_ENTRY = {"type": "sse", "url": "http://%s/mcp/sse" % ADDR}
REPO = "avelino/mcp"
FREQUENT_CALLS = 300


def running():
    try:
        with urllib.request.urlopen("http://%s/health" % ADDR, timeout=2) as r:
            return r.status == 200
    except Exception:   # noqa: BLE001
        return False


def status():
    cj = lib.read_json(CLAUDE_JSON)
    return {"binary": BIN if os.path.exists(BIN) else None, "running": running(),
            "servers": sorted((lib.read_json(SERVERS).get("mcpServers") or {}).keys()),
            "hub_registered": "hub" in (cj.get("mcpServers") or {}),
            "direct": sorted(k for k in (cj.get("mcpServers") or {}) if k != "hub")}


def asset_name():
    arch = {"amd64": "x86_64", "x86_64": "x86_64", "arm64": "aarch64", "aarch64": "aarch64"}.get(
        platform.machine().lower(), platform.machine().lower())
    osn = lib.os_name()
    if osn == "windows":
        return "mcp-%s-pc-windows-msvc.exe" % arch
    if osn == "macos":
        return "mcp-%s-apple-darwin" % arch
    return "mcp-%s-unknown-linux-gnu" % arch


def api(path):
    req = urllib.request.Request("https://api.github.com/repos/%s/%s" % (REPO, path),
                                 headers={"Accept": "application/vnd.github+json", "User-Agent": "mcp-hub-install"})
    with urllib.request.urlopen(req, timeout=20) as r:
        return json.loads(r.read().decode("utf-8"))


def pick_release(tag=None):
    if tag:
        return api("releases/tags/" + tag)
    rels = api("releases?per_page=10")
    if lib.os_name() != "windows":      # stable first everywhere except Windows (see module docstring)
        stable = [r for r in rels if not r.get("prerelease")]
        rels = stable or rels
    want = asset_name()
    for r in rels:
        if any(a["name"] == want for a in r.get("assets") or []):
            return r
    raise SystemExit("no release has an asset named %s" % want)


def install(apply, tag=None):
    rel = pick_release(tag)
    want = asset_name()
    asset = next(a for a in rel["assets"] if a["name"] == want)
    print("release %s (%s) · asset %s · %.1f MB\n-> %s" % (rel["tag_name"], rel.get("published_at", "")[:10], want,
                                                             asset["size"] / 2**20, BIN))
    if not apply:
        print("(dry run - add --apply to download)")
        return 0
    os.makedirs(PROXY_DIR, exist_ok=True)
    if os.path.exists(BIN):
        shutil.copy2(BIN, BIN + time.strftime(".bak-%Y%m%d-%H%M%S"))
    req = urllib.request.Request(asset["browser_download_url"], headers={"User-Agent": "mcp-hub-install"})
    with urllib.request.urlopen(req, timeout=300) as r, open(BIN + ".part", "wb") as f:
        shutil.copyfileobj(r, f)
    if os.path.getsize(BIN + ".part") != asset["size"]:
        os.remove(BIN + ".part")
        raise SystemExit("download size mismatch; nothing installed")
    os.replace(BIN + ".part", BIN)
    if os.name != "nt":
        os.chmod(BIN, 0o755)
    with open(BIN, "rb") as f:
        print("installed. sha256 %s" % hashlib.sha256(f.read()).hexdigest())
    return 0


def plan():
    import mcp_placement
    s = status()
    cj = lib.read_json(CLAUDE_JSON)
    print("proxy binary: %s · running: %s · behind hub: %s" % (s["binary"] or "not installed", s["running"],
                                                               ", ".join(s["servers"]) or "-"))
    print("\n%-28s %-7s %9s  recommendation" % ("global server", "kind", "calls/30d"))
    for name, cfg in sorted((cj.get("mcpServers") or {}).items()):
        if name == "hub":
            continue
        remote = "url" in cfg and "command" not in cfg
        calls = mcp_placement.usage_count(name)
        rec = "keep direct (remote)" if remote else ("keep direct (used constantly)" if calls >= FREQUENT_CALLS
                                                     else "HUB")
        print("%-28s %-7s %9d  %s" % (name, "remote" if remote else "stdio", calls, rec))
    print("\nmove:  python .claude/scripts/mcp_hub.py move <server> [...] --apply")
    return 0


def backup(path):
    if os.path.exists(path):
        b = path + time.strftime(".bak-hub-%Y%m%d-%H%M%S")
        shutil.copy2(path, b)
        return b
    return None


def move(names, apply):
    cj = lib.read_json(CLAUDE_JSON)
    g = cj.get("mcpServers") or {}
    missing = [n for n in names if n not in g]
    if missing:
        raise SystemExit("not in ~/.claude.json global mcpServers: %s" % ", ".join(missing))
    if not names:
        raise SystemExit("name at least one server (see `plan`)")
    print("will move behind the hub: %s" % ", ".join(names))
    print("will write: %s, %s, %s" % (SERVERS, REMOVED, CLAUDE_JSON))
    if not apply:
        print("(dry run - add --apply)")
        return 0
    b = backup(CLAUDE_JSON)
    backup(SERVERS)
    servers = lib.read_json(SERVERS)
    removed = lib.read_json(REMOVED)
    for n in names:
        entry = g.pop(n)
        removed[n] = entry
        servers.setdefault("mcpServers", {})[n] = dict(entry, idle_timeout="adaptive")
    g["hub"] = HUB_ENTRY
    cj["mcpServers"] = g
    for pv in (cj.get("projects") or {}).values():      # a disabled-list entry for a moved server is now stale
        if pv.get("disabledMcpServers"):
            pv["disabledMcpServers"] = [x for x in pv["disabledMcpServers"] if x not in names]
    os.makedirs(PROXY_DIR, exist_ok=True)
    lib.write_json(SERVERS, servers)
    lib.write_json(REMOVED, removed)
    with open(CLAUDE_JSON, "w", encoding="utf-8") as f:
        json.dump(cj, f, indent=2, ensure_ascii=False)
    print("done. backup of ~/.claude.json: %s\nNext: `mcp_hub.py start`, then restart Claude Code." % b)
    return 0


def restore(names, apply):
    removed = lib.read_json(REMOVED)
    names = names or sorted(removed)
    names = [n for n in names if n in removed]
    if not names:
        print("nothing to restore")
        return 0
    print("will move back to ~/.claude.json: %s" % ", ".join(names))
    if not apply:
        print("(dry run - add --apply)")
        return 0
    b = backup(CLAUDE_JSON)
    cj = lib.read_json(CLAUDE_JSON)
    servers = lib.read_json(SERVERS)
    for n in names:
        cj.setdefault("mcpServers", {})[n] = removed.pop(n)
        (servers.get("mcpServers") or {}).pop(n, None)
    if not (servers.get("mcpServers") or {}):
        (cj.get("mcpServers") or {}).pop("hub", None)
    lib.write_json(SERVERS, servers)
    lib.write_json(REMOVED, removed)
    with open(CLAUDE_JSON, "w", encoding="utf-8") as f:
        json.dump(cj, f, indent=2, ensure_ascii=False)
    print("restored. backup: %s. Restart Claude Code." % b)
    return 0


def start():
    if running():
        print("proxy already running on %s" % ADDR)
        return 0
    if not os.path.exists(BIN):
        raise SystemExit("proxy binary missing: python .claude/scripts/mcp_hub.py install --apply")
    log = open(LOGFILE, "ab")
    kwargs = {"stdin": subprocess.DEVNULL, "stdout": log, "stderr": log, "cwd": PROXY_DIR}
    if os.name == "nt":
        kwargs["creationflags"] = 0x00000008 | 0x08000000
    else:
        kwargs["start_new_session"] = True
    subprocess.Popen([BIN, "serve", "--http", ADDR], **kwargs)
    for _ in range(20):
        time.sleep(0.5)
        if running():
            print("proxy started on %s (log: %s)" % (ADDR, LOGFILE))
            return 0
    print("proxy did not answer on %s within 10 s; see %s" % (ADDR, LOGFILE))
    return 1


def autostart_target():
    osn = lib.os_name()
    if osn == "windows":
        return os.path.join(os.environ.get("APPDATA", HOME), "Microsoft", "Windows", "Start Menu", "Programs",
                            "Startup", "mcp-hub.vbs")
    if osn == "macos":
        return os.path.join(HOME, "Library", "LaunchAgents", "local.mcp-hub.plist")
    return os.path.join(HOME, ".config", "systemd", "user", "mcp-hub.service")


def autostart_body():
    osn = lib.os_name()
    if osn == "windows":
        # hidden window; a second copy exits at once because the port is taken
        return ("' MCP hub: starts the proxy hidden at login.\r\n"
                "Set sh = CreateObject(\"WScript.Shell\")\r\n"
                "sh.Run \"cmd /c \"\"\"\"%s\"\" serve --http %s 2>> \"\"%s\"\"\"\"\", 0, False\r\n" % (BIN, ADDR, LOGFILE))
    if osn == "macos":
        return ("<?xml version=\"1.0\" encoding=\"UTF-8\"?>\n<!DOCTYPE plist PUBLIC \"-//Apple//DTD PLIST 1.0//EN\" "
                "\"http://www.apple.com/DTDs/PropertyList-1.0.dtd\">\n<plist version=\"1.0\"><dict>\n"
                "<key>Label</key><string>local.mcp-hub</string>\n<key>ProgramArguments</key><array>"
                "<string>%s</string><string>serve</string><string>--http</string><string>%s</string></array>\n"
                "<key>RunAtLoad</key><true/>\n<key>KeepAlive</key><true/>\n"
                "<key>StandardErrorPath</key><string>%s</string>\n</dict></plist>\n" % (BIN, ADDR, LOGFILE))
    return ("[Unit]\nDescription=MCP hub proxy\n\n[Service]\nExecStart=%s serve --http %s\nRestart=on-failure\n\n"
            "[Install]\nWantedBy=default.target\n" % (BIN, ADDR))


def autostart(remove, apply):
    target = autostart_target()
    print("%s autostart entry: %s" % ("remove" if remove else "write", target))
    if not apply:
        print("(dry run - add --apply)")
        return 0
    if remove:
        try:
            os.remove(target)
        except OSError:
            pass
        return 0
    os.makedirs(os.path.dirname(target), exist_ok=True)
    with open(target, "w", encoding="utf-8", newline="") as f:
        f.write(autostart_body())
    if lib.os_name() == "macos":
        print("load now: launchctl load %s" % target)
    elif lib.os_name() == "linux":
        print("enable: systemctl --user enable --now mcp-hub.service")
    return 0


def main(argv):
    cmd = argv[0] if argv else "status"
    apply = "--apply" in argv
    names = [a for a in argv[1:] if not a.startswith("--") and a != lib.arg(argv, "--tag")]
    if cmd == "status":
        print(json.dumps(status(), indent=2))
        return 0
    if cmd == "plan":
        return plan()
    if cmd == "install":
        return install(apply, lib.arg(argv, "--tag"))
    if cmd == "move":
        return move(names, apply)
    if cmd == "restore":
        return restore(names, apply)
    if cmd == "start":
        return start()
    if cmd == "autostart":
        return autostart("--remove" in argv, apply)
    print(__doc__)
    return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
