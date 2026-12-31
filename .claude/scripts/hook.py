"""Single hook entry point. Same code on every machine; differences come only from the machine
manifest (.claude/machines/<machine>.json) and from which modules are enabled.

  python hook.py start     SessionStart: sync pull, bridge (Last-Session), health, machine, update
  python hook.py prompt    UserPromptSubmit: count messages, remind to take notes / write memory
  python hook.py end       SessionEnd: handover note if memory was not written, verdicts, logs
  python hook.py compact   PreCompact: write the daily log before context is compacted

A hook never crashes the session: errors go to health.json, exit code 0.
"""
import datetime as dt
import os
import re
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import lib  # noqa: E402

STATE = os.path.join(lib.STATE_DIR, "session")
REFLECT_FILE = os.path.join(STATE, "needs_reflection")
SESSIONS_LOG = os.path.join(lib.LOG_DIR, "sessions")
NOTE_EVERY = 6       # every this many messages: "take a note" reminder if there is no work record
REFLECT_MIN = 8      # was 5: five-message quick jobs were being counted as "ended without memory"
LONG_SESSION = 15


def state_path(kind, data=None):
    """Per-session counters: two sessions in the same folder must not share a counter."""
    sid = lib.session_id(data or {})
    return os.path.join(STATE, "%s-%s" % (kind, sid))


def read_small(path, default=""):
    return lib.read_text(path, default).strip()


def write_small(path, text):
    try:
        lib.write_text(path, text)
    except OSError:
        pass


def machine_jobs(key):
    # Tests run in a temporary folder; background jobs may talk to real services. The test env turns them off.
    if os.environ.get("ASSISTANT_NO_JOBS"):
        return []
    try:
        import machine
        return machine.current().get(key) or []
    except Exception:   # noqa: BLE001
        return []


def bridge(budget):
    """Last-Session.md: skip frontmatter, from the first heading up to the budget; the headings of
    the other (parallel) sections are appended as an index. Newest section is on top."""
    _, text = lib.frontmatter(lib.read_text(os.path.join(lib.MEMORY_DIR, "Last-Session.md"), ""))
    text = re.sub(r"<!--.*?-->", "", text, flags=re.S)
    lines = text.split("\n")
    start = next((i for i, l in enumerate(lines) if re.match(r"##? ", l)), None)
    if start is None:
        return ""
    body = lines[start:]
    acc, n = [], 0
    for l in body:
        if n + len(l) + 1 > budget:
            acc.append("...(continues in memory/Last-Session.md)")
            break
        acc.append(l)
        n += len(l) + 1
    out = "\n".join(acc).rstrip()
    others = [l for l in body if l.startswith("## [")][1:9]
    if others:
        out += "\n\nOther sections (in memory/Last-Session.md):\n" + "\n".join(others)
    return out


def inbox_count():
    if not lib.enabled("inbox") or not os.path.isdir(lib.INBOX_DIR):
        return 0
    return sum(1 for f in os.listdir(lib.INBOX_DIR)
               if os.path.isfile(os.path.join(lib.INBOX_DIR, f)) and f.lower() != "readme.md"
               and not f.startswith("."))


def optional(source, fn):
    """Run an optional module's contribution; a failure is recorded, never raised."""
    try:
        return fn()
    except Exception as e:   # noqa: BLE001
        lib.write_health(source, False, "%s: %s" % (type(e).__name__, str(e)[:200]))
        return None


def start():
    data = lib.read_hook_input()
    cfg = lib.config()
    if not cfg:
        lib.emit("SessionStart", "[Setup] assistant-os is not installed in this folder yet. Follow "
                 "CLAUDE.md: run the `setup` skill before anything else.")
        return
    if data.get("source") == "compact" and not lib.already_invoked() and not lib.probing():
        lib.clear_seen(data)
    if lib.enabled("sync") and not lib.already_invoked() and not lib.probing():
        # pull first, read second: the memory we inject may have been written on another machine
        def pull():
            import git_sync
            git_sync.pull()
        optional("sync-pull", pull)
    write_small(state_path("start", data), str(time.time()))
    write_small(state_path("count", data), "0")

    budget = int((cfg.get("budgets") or {}).get("bridge", 3000))
    parts = []
    refl = read_small(REFLECT_FILE)
    if refl:
        parts.append("WARNING: the previous session ended without a memory update: %s. If something "
                     "meaningful happened, update the files in memory/." % refl.replace("\n", " "))
        try:
            if not lib.probing():
                os.remove(REFLECT_FILE)
        except OSError:
            pass
    entries = lib.read_health()
    if entries:
        parts.append("WARNING (system health): a background mechanism has a problem:\n" + "\n".join(
            "- [%s] %s (%s)" % (e.get("source"), e.get("message"), e.get("ts")) for e in entries[:8])
            + "\nFix it or run the `doctor` skill; an entry clears when its source succeeds again.")
    last = bridge(budget) if budget > 0 else ""
    if last:
        parts.append("[Memory - Last Session]\n" + last)

    def machine_ctx():
        import machine
        return machine.context()
    cap = optional("machine", machine_ctx)
    if cap:
        parts.append(cap)
    if lib.enabled("scorecard"):
        def card():
            import scorecard
            return scorecard.brief()
        red = optional("scorecard", card)
        if red:
            parts.append(red)

    def upd():
        import update
        return update.brief()
    u = optional("update", upd)
    if u:
        parts.append(u)

    def prof():
        import onboarding
        return onboarding.brief()
    pb = optional("onboarding", prof)
    if pb:
        parts.append(pb)

    tail = "[Memory] Identity: %s, %s's thinking partner. Continuity is your job." % (
        cfg.get("assistant_name") or "Assistant", cfg.get("user_name") or "the user")
    n = inbox_count()
    if n:
        tail += ("\n[Inbox] %d unprocessed note(s) in inbox/. At a suitable moment ask whether to process "
                 "them (inbox-process skill)." % n)
    parts.append(tail)
    if not lib.already_invoked():
        for job in machine_jobs("session_start_jobs"):
            lib.spawn_detached(job)
    lib.emit("SessionStart", "\n\n".join(parts))


def prompt():
    data = lib.read_hook_input()
    if not lib.config():
        return
    cpath = state_path("count", data)
    try:
        count = int(read_small(cpath, "0") or 0) + 1
    except ValueError:
        count = 1
    write_small(cpath, str(count))
    if count == LONG_SESSION:
        lib.emit("UserPromptSubmit", "[Memory] The session is getting long. Before finishing, update "
                 "memory/Last-Session.md and memory/Threads.md (session-close skill).")
    elif count % NOTE_EVERY == 0:
        # small interim notes: if the session ends unclosed, the handover note is built from them
        import work_log
        try:
            started = float(read_small(state_path("start", data), "0") or 0)
        except ValueError:
            started = 0.0
        # whole seconds: record timestamps are truncated to the second, so a record written in the
        # same second the session started must still count as "in this session"
        base = dt.datetime.fromtimestamp(int(started or time.time() - NOTE_EVERY * 240)).astimezone()
        mine = [1 for when, meta, _, _ in work_log.records()[:40]
                if when >= base and meta.get("machine") == lib.machine_name()]
        if not mine:
            lib.emit("UserPromptSubmit", "[Interim note] %d messages and no work record in this session. "
                     "If something meaningful was done, take a one-line note: `python "
                     ".claude/scripts/work_log.py add --summary \"...\" --ref <file>`. If the session ends "
                     "without being closed, the handover note is built from these." % count)


def end():
    if lib.already_invoked() or not lib.config():
        return
    data = lib.read_hook_input()
    spath, cpath = state_path("start", data), state_path("count", data)
    try:
        started = float(read_small(spath, "0") or 0)
    except ValueError:
        started = 0.0
    try:
        prompts = int(read_small(cpath, "0") or 0)
    except ValueError:
        prompts = 0
    transcript = str(data.get("transcript_path") or "")
    sid = lib.session_id(data)
    last = os.path.join(lib.MEMORY_DIR, "Last-Session.md")
    modified = False
    try:
        modified = bool(started) and os.path.getmtime(last) > started
    except OSError:
        pass
    if not started:      # the setup session: it began before there were hooks, so there is no start time
        def written():
            import auto_note
            return auto_note.wrote_memory(transcript)
        modified = bool(optional("auto-note", written))
    auto = False
    if started:
        # automatic handover note: if this session did not write Last-Session, build one from the work records
        def note():
            import auto_note
            return auto_note.write(["--start", str(started), "--session", sid[:8], "--prompts", str(prompts),
                                    "--transcript", transcript])
        auto = optional("auto-note", note) or False
    if prompts >= REFLECT_MIN and not modified and not auto:
        write_small(REFLECT_FILE, "%d messages, %s" % (prompts, time.strftime("%Y-%m-%d %H:%M")))
    if prompts > 0:
        optional("session-log", lambda: lib.append_jsonl(
            os.path.join(SESSIONS_LOG, lib.month(), lib.machine_name() + ".jsonl"),
            {"ts": time.strftime("%Y-%m-%dT%H:%M:%S"), "session": sid, "prompts": prompts,
             "minutes": int((time.time() - started) / 60) if started else None,
             # written = the session wrote Last-Session itself · auto = handover note built from work
             # records · auto-empty = handover note with nothing to say · none = nothing at all
             "memory": {"records": "auto", "empty": "auto-empty"}.get(auto) or ("written" if modified else "none")}))
    for p in (spath, cpath):
        try:
            os.remove(p)
        except OSError:
            pass
    if transcript and prompts > 0:
        lib.spawn_detached("lesson_tracker.py", ["auto", "--transcript", transcript, "--session", sid])
        if lib.enabled("daily-log"):     # no log for a session that closed without a word
            lib.spawn_detached("daily_log.py", [transcript, sid])
    if lib.enabled("scorecard"):
        lib.spawn_detached("scorecard.py", ["--write"])
    if lib.enabled("sync"):
        lib.spawn_detached("git_sync.py", ["commit"])
    for job in machine_jobs("session_end_jobs"):
        lib.spawn_detached(job)


def compact():
    if lib.already_invoked() or not lib.enabled("daily-log"):
        return
    data = lib.read_hook_input()
    lib.spawn_detached("daily_log.py", [str(data.get("transcript_path") or ""), lib.session_id(data)])


def main():
    mode = sys.argv[1] if len(sys.argv) > 1 else ""
    fn = {"start": start, "prompt": prompt, "end": end, "compact": compact}.get(mode)
    if not fn:
        sys.stderr.write("usage: hook.py start|prompt|end|compact\n")
        return 2
    return lib.safe_main("hook-" + mode, fn)


if __name__ == "__main__":
    sys.exit(main())
