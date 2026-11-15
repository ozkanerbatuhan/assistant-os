"""Vault sync: ff-only pull at session start, commit + push at session end.

Scope: every change in the folder, with these exceptions:
  - binary / archive files (SKIP_EXT) - those are committed by hand;
  - files larger than MAX_BYTES;
  - text files containing secrets (lib.has_secret) - not added, health warns
    (lesson secret-scan-before-commit).
A narrow scope (memory folder only) once caused project notes to pile up on one machine
while the other never saw them.

Safety: nothing is ever pushed to the public template repository. If the branch tracks the
configured `upstream` URL, push is refused and health says to add a private remote.

GIT_TERMINAL_PROMPT=0: if credentials are asked for, fail immediately instead of
hanging in the background (LESSON 3 - silence is the default failure mode).
"""

import os
import subprocess
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import lib

# Avoid a CMD window flashing for every git call when invoked from pythonw (no console).
NO_WINDOW = 0x08000000 if os.name == "nt" else 0


def _rel(path):
    return os.path.relpath(path, lib.ROOT).replace(os.sep, "/")


def _git(args, timeout=20):
    env = dict(os.environ)
    env["GIT_TERMINAL_PROMPT"] = "0"
    env["GIT_OPTIONAL_LOCKS"] = "0"
    try:
        r = subprocess.run(["git"] + args, cwd=lib.ROOT, env=env,
                           capture_output=True, timeout=timeout, creationflags=NO_WINDOW,
                           encoding="utf-8", errors="replace")
        return r.returncode, (r.stdout or "").strip(), (r.stderr or "").strip()
    except subprocess.TimeoutExpired:
        return 124, "", "timed out (%ss)" % timeout
    except OSError as e:
        return 1, "", "could not run git: %s" % e


def _is_repo():
    return os.path.isdir(os.path.join(lib.ROOT, ".git"))


def memory_paths():
    """Return memory and daily-log folders relative to the vault root.

    The old code found the memory folder by glob because macOS NFD normalization
    could encode the folder name differently. The new layout uses fixed paths.
    """
    out = []
    if os.path.isdir(lib.MEMORY_DIR):
        out.append(_rel(lib.MEMORY_DIR))
    daily = os.path.join(lib.LOG_DIR, "daily")
    if os.path.isdir(daily):
        out.append(_rel(daily))
    return out


SKIP_EXT = {
    ".zip", ".7z", ".rar",
    ".exe", ".dll", ".bin", ".elf", ".log", ".tmp",
}
MAX_BYTES = 5 * 1024 * 1024
TEXT_EXT = {".md", ".txt", ".py", ".ps1", ".sh", ".json", ".js", ".html", ".css",
            ".yml", ".yaml", ".toml", ".csv", ".ini", ".cfg"}


def changed_files():
    """List of (status, path); -z keeps Unicode/emoji paths intact."""
    # _git() strips output; the leading space of the first entry's " M" is lost, raw is needed here
    env = dict(os.environ, GIT_TERMINAL_PROMPT="0", GIT_OPTIONAL_LOCKS="0")
    r = subprocess.run(["git", "-c", "core.quotepath=false", "status", "--porcelain=v1",
                        "-z", "-uall"], cwd=lib.ROOT, env=env, capture_output=True,
                       creationflags=NO_WINDOW,
                       timeout=30, encoding="utf-8", errors="replace")
    if r.returncode != 0:
        raise RuntimeError("git status: %s" % (r.stderr or "")[:200])
    items, parts, i = [], (r.stdout or "").split("\0"), 0
    while i < len(parts):
        e = parts[i]
        i += 1
        if len(e) < 4:
            continue
        st, path = e[:2], e[3:]
        if st[0] in "RC":  # rename: next part is the old path
            i += 1
        items.append((st, path))
    return items


def select_paths():
    """Paths to commit + those skipped because of secrets."""
    take, secret = [], []
    for st, path in changed_files():
        full = os.path.join(lib.ROOT, path)
        ext = os.path.splitext(path)[1].lower()
        if ext in SKIP_EXT:
            continue
        if os.path.isfile(full):
            if os.path.getsize(full) > MAX_BYTES:
                continue
            if ext in TEXT_EXT:
                try:
                    text = lib.read_text(full)
                except (OSError, UnicodeDecodeError):
                    text = ""
                if lib.has_secret(text):
                    secret.append(path)
                    continue
        take.append(path)  # deleted files also land here: git add -A removes them
    return take, secret


MODIFIED_RE = None


def refresh_modified(items):
    """Refresh the frontmatter 'modified:' field of changed notes to today.

    6 Oct 2026 scan: 51 notes had changed content but 'modified' was never updated
    (Lifeline.md said 26 Sep, written 5 Oct) - Dataview tables and staleness checks
    read the wrong date. A manually maintained field rots; refresh it at commit time.
    Only tracked + changed (status M) .md; generated folders (daily logs, lessons,
    templates) are excluded.
    """
    import re
    global MODIFIED_RE
    MODIFIED_RE = MODIFIED_RE or re.compile(r"(?m)^modified:[ \t]*(\d{4}-\d{2}-\d{2})[^\r\n]*")
    today = time.strftime("%Y-%m-%d")
    n = 0
    daily_prefix = _rel(os.path.join(lib.LOG_DIR, "daily")) + "/"
    lessons_prefix = _rel(lib.LESSONS_DIR) + "/"
    for st, path in items:
        if "M" not in st or not path.endswith(".md"):
            continue
        norm = path.replace("\\", "/")
        if norm.startswith(daily_prefix) or norm.startswith(lessons_prefix) or "Templates/" in norm:
            continue
        full = os.path.join(lib.ROOT, path)
        try:
            raw = open(full, "rb").read().decode("utf-8")
        except (OSError, UnicodeDecodeError):
            continue
        if not raw.startswith("---"):
            continue
        end = raw.find("\n---", 3)
        m = MODIFIED_RE.search(raw, 0, end if end != -1 else 0)
        if not m or m.group(1) >= today:
            continue
        new = raw[:m.start()] + "modified: " + today + raw[m.end():]
        with open(full, "wb") as f:
            f.write(new.encode("utf-8"))
        n += 1
    return n


def pull():
    if not _is_repo():
        return
    rc, _, _ = _git(["rev-parse", "--abbrev-ref", "@{u}"], timeout=5)
    if rc != 0:
        return  # no upstream - pass silently, not an error
    rc, _, err = _git(["pull", "--ff-only", "--no-rebase"], timeout=12)
    if rc != 0 and ("Diverging" in err or "diverg" in err or "Not possible to fast-forward" in err):
        # There are local unpushed commits + new remote commits: ff-only always rejects here
        # and the vault would open stale (3 Oct 2026: 8 days). Move local commits on top of
        # remote; if it conflicts, abort and report (14 Nov 2026).
        rc, _, err = _git(["pull", "--rebase", "--autostash"], timeout=40)
        if rc != 0:
            _git(["rebase", "--abort"], timeout=20)
            lib.write_health("gitsync-pull", False,
                             "branch diverged and rebase conflicted - merge manually: %s" % err[:150])
            return
    if rc != 0:
        lib.write_health("gitsync-pull", False,
                         "pull failed, vault may be stale: %s" % err[:200])
    else:
        lib.write_health("gitsync-pull", True, "")


def _norm_url(u):
    u = (u or "").strip().lower().rstrip("/")
    if u.endswith(".git"):
        u = u[:-4]
    return u.replace("git@github.com:", "https://github.com/")


def tracks_template():
    """True when the current branch pushes to the public template this folder was cloned from."""
    template = _norm_url(lib.config().get("upstream")
                         or lib.read_json(os.path.join(lib.CLAUDE_DIR, "upstream.json")).get("repo"))
    if not template:
        return False
    rc, ref, _ = _git(["rev-parse", "--abbrev-ref", "@{u}"], timeout=5)
    if rc != 0 or "/" not in ref:
        return False
    rc, url, _ = _git(["remote", "get-url", "--push", ref.split("/", 1)[0]], timeout=5)
    return rc == 0 and _norm_url(url) == template


def commit_memory():
    if not _is_repo():
        return
    try:
        refresh_modified(changed_files())
    except Exception as e:  # date refresh must never stop the commit
        lib.write_health("gitsync-modified", False, str(e)[:200])
    take, secret = select_paths()
    if secret:
        lib.write_health("gitsync-secret", False,
                         "contains secret, not committed: %s" % ", ".join(secret[:5]))
    else:
        lib.write_health("gitsync-secret", True, "")

    if take:
        # in chunks: Windows command line breaks around 32K characters
        for i in range(0, len(take), 100):
            rc, _, err = _git(["add", "-A", "--"] + take[i:i + 100], timeout=60)
            if rc != 0:
                lib.write_health("gitsync-commit", False, "git add: %s" % err[:200])
                return
        rc, _, _ = _git(["diff", "--cached", "--quiet"])
        if rc != 0:
            msg = ("Session log: %s\n\nAutomatic from SessionEnd hook (%d files).\n"
                   "Machine: %s" % (time.strftime("%Y-%m-%d %H:%M"), len(take),
                                    lib.machine_name()))
            rc, _, err = _git(["commit", "-m", msg])
            if rc != 0:
                lib.write_health("gitsync-commit", False, "git commit: %s" % err[:200])
                return
    lib.write_health("gitsync-commit", True, "")

    # Try push even without a new commit: commits whose previous push failed should not get stuck
    rc, out, _ = _git(["rev-list", "--count", "@{u}..HEAD"], timeout=10)
    if rc != 0 or out.strip() == "0":
        lib.write_health("gitsync-push", True, "")
        return
    if tracks_template():
        lib.write_health("gitsync-push", False,
                         "this branch tracks the public template repo; private notes are NOT pushed. "
                         "Add your own private remote: git remote rename origin upstream && "
                         "git remote add origin <private url> && git push -u origin HEAD")
        return
    rc, _, err = _git(["push"], timeout=40)
    if rc != 0 and ("rejected" in err or "fetch first" in err or "non-fast-forward" in err):
        # the other machine pushed first: rebase, and if it conflicts abort and report
        rc2, _, err2 = _git(["pull", "--rebase", "--no-autostash"], timeout=40)
        if rc2 != 0:
            _git(["rebase", "--abort"], timeout=20)
            lib.write_health("gitsync-push", False,
                             "push rejected, rebase conflicted - merge manually: %s" % err2[:150])
            return
        rc, _, err = _git(["push"], timeout=40)
    if rc != 0:
        lib.write_health("gitsync-push", False,
                         "commit created but push failed: %s" % err[:200])
    else:
        lib.write_health("gitsync-push", True, "")

if __name__ == "__main__":
    cmd = sys.argv[1] if len(sys.argv) > 1 else ""
    if cmd == "pull":
        pull()
    elif cmd == "commit":
        commit_memory()
    else:
        sys.stderr.write("usage: git_sync.py pull|commit\n")
        sys.exit(2)
