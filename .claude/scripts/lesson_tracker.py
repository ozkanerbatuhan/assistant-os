"""Lesson tracking: how often was a lesson injected, did it help, how confident is it, could it
become a script. No model call.

  python lesson_tracker.py pending [--hours 12]      lessons injected in the last session, no verdict yet
  python lesson_tracker.py add --lesson X --verdict helped|misled|irrelevant|recurred [--note "..."] [--session ID]
                                recurred = the lesson EXISTED and the mistake was made anyway (text was not enough)
  python lesson_tracker.py confidence X single-incident|repeated|measured
  python lesson_tracker.py report [--days 60]        recurring / misleading / useless / prune / script candidates
  python lesson_tracker.py auto --transcript P --session ID     (session end) evidence-only verdicts

Data: recall.py -> log/recall/YYYY-MM/<machine>.jsonl (injections);
      add       -> log/lesson-feedback/YYYY-MM/<machine>.jsonl (verdicts).
One file per machine: two machines writing at once never conflict in git.
Confidence lives in the lesson's frontmatter (`confidence:`), "unknown" if absent.
  single-incident = came out of one event · repeated = confirmed in at least two separate events ·
  measured = measured with a number or a test.

`recurred` is the measure of the goal "a system that does not repeat mistakes". A lesson that got
one `recurred` is not enough as text: the report puts it on top as a guard / skill-step candidate.
guard.py writes one itself for every command it blocks.
"""
import datetime as dt
import glob
import json
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import lib  # noqa: E402

VERDICTS = ("helped", "misled", "irrelevant", "recurred")
CONFIDENCE = ("single-incident", "repeated", "measured")
RECALL_DIR = os.path.join(lib.LOG_DIR, "recall")
FEEDBACK_DIR = os.path.join(lib.LOG_DIR, "lesson-feedback")
# Trace of a mechanical check: a command in "How to apply" means the lesson could become a script/guard
COMMAND_RE = re.compile(r"`(?:python3?|py|grep|curl|git|npm|npx|pnpm|yarn|cargo|go|make|docker|ssh|scp|"
                        r"dotnet|powershell|pwsh|sed|diff|find|pytest|ruff|eslint)\b[^`]*`")
arg = lib.arg


def read_rows(root):
    rows = []
    for path in glob.glob(os.path.join(root, "*", "*.jsonl")):
        for r in lib.read_jsonl(path):
            try:
                r["_ts"] = dt.datetime.fromisoformat(r["ts"])
            except (ValueError, KeyError, TypeError):
                continue
            r["_machine"] = os.path.basename(path)[:-6]
            rows.append(r)
    rows.sort(key=lambda r: r["_ts"])
    return rows


def lessons():
    """slug -> (path, text). INDEX.md is not a lesson."""
    out = {}
    for p in glob.glob(os.path.join(lib.LESSONS_DIR, "*.md")):
        if os.path.basename(p) != "INDEX.md":
            out[os.path.basename(p)[:-3]] = (p, lib.read_text(p, ""))
    return out


def confidence_of(text):
    return lib.frontmatter(text)[0].get("confidence", "unknown")


def write_verdict(session, lesson, verdict, note="", auto=False):
    row = {"ts": dt.datetime.now().isoformat(timespec="seconds"), "session": session, "lesson": lesson,
           "verdict": verdict, "note": note}
    if auto:
        row["auto"] = True
    lib.append_jsonl(os.path.join(FEEDBACK_DIR, lib.month(), lib.machine_name() + ".jsonl"), row)


def cmd_pending(argv):
    hours = float(arg(argv, "--hours", 12))
    since = dt.datetime.now() - dt.timedelta(hours=hours)
    mine = [r for r in read_rows(RECALL_DIR) if r["_machine"] == lib.machine_name() and r["_ts"] >= since]
    if not mine:
        print("no lesson was injected in the last %g hours" % hours)
        return 0
    session = arg(argv, "--session") or mine[-1]["session"]
    judged = {(r.get("session"), r.get("lesson")) for r in read_rows(FEEDBACK_DIR)}
    seen, order = {}, []
    for r in mine:
        if r["session"] != session:
            continue
        for l in r.get("lessons") or []:
            if l not in seen:
                order.append(l)
            seen[l] = seen.get(l, 0) + 1
    todo = [l for l in order if (session, l) not in judged]
    print("session %s: %d lessons injected, %d without a verdict" % (session[:8] or "-", len(order), len(todo)))
    for l in todo:
        print("  %-45s x%d" % (l, seen[l]))
    if todo:
        print("verdict: python .claude/scripts/lesson_tracker.py add --session %s --lesson <name> "
              "--verdict helped|misled|irrelevant" % session)
    return 0


def cmd_add(argv):
    lesson, verdict = arg(argv, "--lesson"), arg(argv, "--verdict")
    if not lesson or verdict not in VERDICTS:
        print("--lesson <name> --verdict %s" % "|".join(VERDICTS))
        return 1
    if lesson not in lessons():
        print("no such lesson: %s" % lesson)
        return 1
    session = arg(argv, "--session")
    if session is None:
        # same rule as `pending`: this machine's latest injection session. Picking the last session
        # in which the lesson appeared wrote the verdict to the other window when two ran in parallel.
        mine = [r for r in read_rows(RECALL_DIR) if r["_machine"] == lib.machine_name()]
        session = mine[-1]["session"] if mine else ""
    write_verdict(session, lesson, verdict, arg(argv, "--note", ""))
    print("recorded: %s -> %s (session %s)" % (lesson, verdict, session[:8] or "-"))
    if verdict == "recurred":
        print("The lesson existed and the mistake still happened: text is not enough. Turn it into a "
              "guard (.claude/guards.json) or a skill step.")
    return 0


def cmd_confidence(argv):
    if len(argv) < 2 or argv[1] not in CONFIDENCE:
        print("confidence <lesson> %s" % "|".join(CONFIDENCE))
        return 1
    name, level = argv[0], argv[1]
    found = lessons().get(name)
    if not found:
        print("no such lesson: %s" % name)
        return 1
    path, text = found
    if not text.startswith("---"):
        text = "---\nname: %s\n---\n%s" % (name, text)
    head, sep, body = text.partition("\n---")
    if re.search(r"(?m)^confidence:", head):
        head = re.sub(r"(?m)^confidence:.*$", "confidence: " + level, head)
    else:
        head += "\nconfidence: " + level
    lib.write_text(path, head + sep + body)
    print("%s: confidence %s" % (name, level))
    return 0


def cmd_auto(argv):
    """Session end: for injections without a manual verdict, write one ONLY WHEN THERE IS EVIDENCE.

    Evidence = the lesson's slug appears in the assistant's answer / command, or the lesson file
    was opened. With evidence: `helped` + `auto: true`. WITHOUT evidence nothing is written:
    absence of a mention is not proof of irrelevance (the lesson may have been applied silently),
    so it stays "undecided"; the scorecard counts those separately and the weekly review samples them."""
    transcript, session = arg(argv, "--transcript"), arg(argv, "--session") or ""
    if not transcript or not os.path.exists(transcript):
        return 0
    session = lib.session_id({"session_id": session, "transcript_path": transcript})
    injected = []
    for r in read_rows(RECALL_DIR):
        if r.get("session") == session:
            for l in r.get("lessons") or []:
                if l not in injected:
                    injected.append(l)
    if not injected:
        return 0
    judged = {r.get("lesson") for r in read_rows(FEEDBACK_DIR) if r.get("session") == session}
    todo = [l for l in injected if l not in judged]
    if not todo:
        return 0
    said = []          # everything the assistant wrote / ran (injected text excluded)
    with open(transcript, encoding="utf-8", errors="replace") as f:
        for line in f:
            if '"assistant"' not in line:
                continue
            try:
                d = json.loads(line)
            except ValueError:
                continue
            if d.get("type") != "assistant":
                continue
            for c in (d.get("message") or {}).get("content") or []:
                if not isinstance(c, dict):
                    continue
                if c.get("type") == "text":
                    said.append(c.get("text") or "")
                elif c.get("type") == "tool_use":
                    said.append(json.dumps(c.get("input") or {}, ensure_ascii=False))
    blob = "\n".join(said)
    n = 0
    for l in todo:
        if re.search(r"(?<![\w-])%s(?![\w-])" % re.escape(l), blob):
            write_verdict(session, l, "helped", "auto: lesson name appeared in the answer / command", auto=True)
            n += 1
    print("auto verdicts: %d with evidence, %d undecided (session %s)" % (n, len(todo) - n, session[:8]))
    return 0


def tool_texts():
    """Where a lesson can be 'enforced': guards, scripts, skills."""
    out = []
    paths = [os.path.join(lib.CLAUDE_DIR, "guards.json")]
    paths += glob.glob(os.path.join(lib.SCRIPTS, "*.py"))
    paths += glob.glob(os.path.join(lib.CLAUDE_DIR, "skills", "*", "SKILL.md"))
    for p in paths:
        if os.path.basename(p) == "lesson_tracker.py":
            continue
        out.append(lib.read_text(p, ""))
    return "\n".join(out)


def stats(days):
    now = dt.datetime.now()
    start = now - dt.timedelta(days=days)
    inj, fb = read_rows(RECALL_DIR), read_rows(FEEDBACK_DIR)
    les = lessons()
    st = {k: {"sessions": set(), "last": None, "helped": 0, "misled": 0, "irrelevant": 0,
              "recurred": 0, "notes": []} for k in les}
    for r in inj:
        if r["_ts"] < start:
            continue
        for l in r.get("lessons") or []:
            if l in st:
                st[l]["sessions"].add(r.get("session"))
                st[l]["last"] = r["_ts"]
    for r in fb:
        l = r.get("lesson")
        if r["_ts"] >= start and r.get("verdict") in VERDICTS:
            # a guard may name a lesson the user has since deleted: still count it
            s = st.setdefault(l, {"sessions": set(), "last": None, "helped": 0, "misled": 0,
                                  "irrelevant": 0, "recurred": 0, "notes": []})
            s[r["verdict"]] += 1
            if r["verdict"] == "recurred" and r.get("note"):
                s["notes"].append("%s %s" % (r["_ts"].strftime("%m-%d"), str(r["note"])[:90]))
    return st, les, inj, fb, start, now


def cmd_report(argv):
    days = int(arg(argv, "--days", 60))
    st, les, inj, fb, start, now = stats(days)
    first = inj[0]["_ts"] if inj else now
    covered = (now - max(first, start)).days
    conf = {k: confidence_of(t) for k, (_, t) in les.items()}

    print("# Lesson report (%d days; records since %s, %d days covered)" % (days, first.date(), covered))
    print("lessons %d · injected %d · verdicts %d · with a confidence label %d" % (
        len(les), sum(1 for s in st.values() if s["sessions"]),
        sum(1 for r in fb if r["_ts"] >= start), sum(1 for c in conf.values() if c != "unknown")))

    print("\n## Repeated mistakes (recurred >= 1) — the lesson existed, it happened again: make it a guard or a skill step")
    rows = [k for k, s in st.items() if s["recurred"]]
    tools = tool_texts() if rows else ""
    for k in sorted(rows, key=lambda k: -st[k]["recurred"]):
        print("- %s (x%d)%s" % (k, st[k]["recurred"],
                                " — named in a guard/skill" if k in tools else " — UNPROTECTED"))
        for n in st[k]["notes"][-3:]:
            print("    %s" % n)
    print("(none)" if not rows else "")

    print("## Misleading (misled >= 1) — fix or delete")
    rows = [k for k, s in st.items() if s["misled"]]
    for k in sorted(rows, key=lambda k: -st[k]["misled"]):
        print("- %s (misled %d, helped %d)" % (k, st[k]["misled"], st[k]["helped"]))
    print("(none)" if not rows else "")

    print("## Never helped (irrelevant >= 3, helped 0) — narrow or delete")
    rows = [k for k, s in st.items() if s["irrelevant"] >= 3 and not s["helped"]]
    for k in rows:
        print("- %s (irrelevant %d)" % (k, st[k]["irrelevant"]))
    print("(none)" if not rows else "")

    print("## Prune candidates (confidence unknown/single-incident, never injected in %d days)" % days)
    if covered < days:
        print("(not enough data: records cover %d days, meaningful once %d days have passed)" % (covered, days))
    else:
        rows = [k for k in les if not st[k]["sessions"] and conf[k] in ("unknown", "single-incident")]
        for k in sorted(rows):
            print("- %s (%s)" % (k, conf[k]))
        print("(none)" if not rows else "")

    print("\n## No confidence label — most injected first (top 15)")
    rows = sorted((k for k in les if conf[k] == "unknown"), key=lambda k: -len(st[k]["sessions"]))[:15]
    for k in rows:
        print("- %s (%d sessions)" % (k, len(st[k]["sessions"])))
    print("label: python .claude/scripts/lesson_tracker.py confidence <lesson> %s" % "|".join(CONFIDENCE))

    print("\n## Script / guard candidates (a command in 'How to apply', named in no tool)")
    tools = tool_texts()
    rows = []
    for k, (_, t) in les.items():
        cmds = COMMAND_RE.findall(t)
        # `script: no` = judged "needs judgement / one-off"; `script: done` = automated elsewhere
        if lib.frontmatter(t)[0].get("script", "") in ("no", "done"):
            continue
        if cmds and k not in tools:
            rows.append((k, cmds[0][:70]))
    for k, c in sorted(rows):
        print("- %s — %s" % (k, c))
    print("(none)" if not rows else "")
    return 0


def main(argv):
    cmd, rest = (argv[0], argv[1:]) if argv else ("", [])
    fn = {"pending": cmd_pending, "add": cmd_add, "confidence": cmd_confidence, "report": cmd_report,
          "auto": cmd_auto}.get(cmd)
    if not fn:
        print(__doc__)
        return 1
    return fn(rest)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
