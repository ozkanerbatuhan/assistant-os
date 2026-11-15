"""Scorecard: measures OUTCOMES, not activity. "Is the system working" rather than "what was used".
Every red line names what to do about it.

  python scorecard.py [--days 7]     show the card
  python scorecard.py --write        log/scorecard/<ISO week>-<machine>.json (NUMBERS only)
  python scorecard.py --brief        one line for session start (from the last written card)
  python scorecard.py --json

Measures (all are proxies: counts from the system's own logs, not judgement):
  repeated_mistakes   `recurred` verdicts: a lesson existed and the mistake happened anyway
  guard_blocks        of those, how many were caught by a guard (caught = no damage, but the habit persists)
  lesson_hit          helped / (verdicts given) on injected lessons, %
  lesson_undecided    injected lessons that never got a verdict, %
  no_memory           sessions with 8+ messages that left nothing behind: no Last-Session section
                      and not a single work record (an empty automatic note counts as nothing), %
  auto_notes          sessions rescued by the automatic handover note, %
  health_problems     entries currently in health.json
  work_records        work-log records (context, not a target)
  worker_bad / worker_unrated   (only with the `workers` module) worker answers judged bad / never verified, %

Targets are provisional: tune them after three weeks of your own numbers
(installed.json -> "scorecard_targets": {"no_memory": [15, 35]}).
"""
import datetime as dt
import glob
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import lib  # noqa: E402

OUT_DIR = os.path.join(lib.LOG_DIR, "scorecard")
MIN_PROMPTS = 8
MIN_SAMPLE = 5
# (measure, good direction, amber, red, unit, what to do)
TARGETS = [
    ("repeated_mistakes", "low", 2, 5, "", "Turn the lesson that recurred into a guard (.claude/guards.json) or a skill step: `lesson_tracker.py report`."),
    ("guard_blocks", "low", 10, 25, "", "Look at the guard that fires most; write the habit into the skill or CLAUDE.md so the attempt stops."),
    ("lesson_hit", "high", 40.0, 20.0, "%", "Mostly irrelevant? Raise the recall threshold or narrow the lesson's description."),
    ("lesson_undecided", "low", 50.0, 80.0, "%", "Sample 10 undecided lessons and give verdicts by hand (weekly-review)."),
    ("no_memory", "low", 15.0, 35.0, "%", "Sessions ended without session-close. Is the reminder not enough? Close sessions explicitly."),
    ("health_problems", "low", 1, 3, "", "Run the doctor skill; a background mechanism is failing."),
    ("worker_bad", "low", 10.0, 25.0, "%", "Remove the model that gets bad verdicts from that job kind in .claude/workers.json."),
    ("worker_unrated", "low", 25.0, 50.0, "%", "Worker answers were used without verification: `worker_task.py rate`."),
]


def targets():
    over = lib.config().get("scorecard_targets") or {}
    return [(m, g, over.get(m, [a, r])[0], over.get(m, [a, r])[1], u, w) for m, g, a, r, u, w in TARGETS]


def status(value, good, amber, red):
    if value is None:
        return "no data"
    if good == "low":
        return "red" if value >= red else ("amber" if value >= amber else "green")
    return "red" if value <= red else ("amber" if value <= amber else "green")


def pct(a, b):
    return round(100.0 * a / b, 1) if b else None


def rows(folder, since):
    out = []
    for p in glob.glob(os.path.join(lib.LOG_DIR, folder, "*", "*.jsonl")):
        for r in lib.read_jsonl(p):
            try:
                if dt.datetime.fromisoformat(r["ts"]) >= since:
                    out.append(r)
            except (KeyError, ValueError, TypeError):
                continue
    return out


def measure(days=7):
    since = dt.datetime.now() - dt.timedelta(days=days)
    fb = rows("lesson-feedback", since)
    inj = rows("recall", since)
    ses = [s for s in rows("sessions", since) if (s.get("prompts") or 0) >= MIN_PROMPTS]
    recurred = [r for r in fb if r.get("verdict") == "recurred"]
    injected = {(r.get("session"), l) for r in inj for l in r.get("lessons") or []}
    judged = {(r.get("session"), r.get("lesson")) for r in fb if r.get("verdict") != "recurred"}
    verdicts = [r for r in fb if r.get("verdict") in ("helped", "misled", "irrelevant")]
    m = {
        "repeated_mistakes": len(recurred),
        "guard_blocks": sum(1 for r in recurred if str(r.get("note", "")).startswith("guard ")),
        # percentages need a minimum sample: one undecided lesson out of one is not "100% red"
        "lesson_hit": pct(sum(1 for r in verdicts if r["verdict"] == "helped"), len(verdicts))
        if len(verdicts) >= MIN_SAMPLE else None,
        "lesson_undecided": pct(len(injected - judged), len(injected)) if len(injected) >= MIN_SAMPLE * 2 else None,
        "no_memory": pct(sum(1 for s in ses if s.get("memory") in ("none", "auto-empty")), len(ses))
        if len(ses) >= MIN_SAMPLE else None,
        "auto_notes": pct(sum(1 for s in ses if s.get("memory") == "auto"), len(ses)),
        "health_problems": len(lib.read_health()),
        "work_records": 0,
        "sessions": len(ses),
    }
    try:
        import work_log
        aware = since.astimezone()
        m["work_records"] = sum(1 for w, _, _, _ in work_log.records() if w >= aware)
    except Exception:   # noqa: BLE001
        pass
    if lib.enabled("workers"):
        try:
            import worker_task
            s = worker_task.summary(days)
            m["worker_bad"] = pct(s["bad"], s["rated"])
            m["worker_unrated"] = pct(s["ok"] - s["rated"], s["ok"])
        except Exception:   # noqa: BLE001
            pass
    return m


def card(days=7):
    m = measure(days)
    lines = []
    for name, good, amber, red, unit, todo in targets():
        if name not in m:
            continue
        lines.append({"measure": name, "value": m[name], "unit": unit,
                      "status": status(m[name], good, amber, red), "todo": todo})
    return {"week": dt.date.today().strftime("%G-W%V"), "machine": lib.machine_name(), "days": days,
            "written": lib.today(), "context": {k: m[k] for k in ("sessions", "work_records", "auto_notes")},
            "lines": lines}


def write(days=7):
    c = card(days)
    path = os.path.join(OUT_DIR, "%s-%s.json" % (c["week"], c["machine"]))
    lib.write_json(path, c)
    return path


def brief():
    """Session-start line: reads the last written card only, computes nothing."""
    files = sorted(glob.glob(os.path.join(OUT_DIR, "*-%s.json" % lib.machine_name())))
    if not files:
        return ""
    c = lib.read_json(files[-1])
    red = ["%s %s%s" % (l["measure"], l["value"], l.get("unit", "")) for l in c.get("lines") or []
           if l.get("status") == "red"]
    if not red:
        return ""
    return ("[Scorecard %s] red: %s. Take care in these areas; what to do: "
            "`python .claude/scripts/scorecard.py`." % (c.get("week"), ", ".join(red)))


def show(c):
    icon = {"green": "OK ", "amber": "!  ", "red": "RED", "no data": "-  "}
    print("Scorecard %s · %s · last %d days · %d sessions (8+ messages) · %d work records" % (
        c["week"], c["machine"], c["days"], c["context"]["sessions"], c["context"]["work_records"]))
    for l in c["lines"]:
        v = "no data" if l["value"] is None else "%s%s" % (l["value"], l["unit"])
        print("  %s %-18s %8s%s" % (icon[l["status"]], l["measure"], v,
                                    "   -> " + l["todo"] if l["status"] in ("red", "amber") else ""))


def main(argv):
    days = int(lib.arg(argv, "--days", 7))
    if "--brief" in argv:
        print(brief())
    elif "--write" in argv:
        write(days)
    elif "--json" in argv:
        print(json.dumps(card(days), ensure_ascii=False, indent=2))
    else:
        show(card(days))
    return 0


if __name__ == "__main__":
    if "--write" in sys.argv:      # runs detached at session end: never raise
        sys.exit(lib.safe_main("scorecard", lambda: main(sys.argv[1:])))
    sys.exit(main(sys.argv[1:]))
