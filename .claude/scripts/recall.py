"""UserPromptSubmit hook: adds the lessons and notes relevant to the message to the context.
Fully local (BM25), no model call, sends nothing anywhere.

Design decisions (each one measured on real messages before it was kept):
- ADD ONLY. Session-start context (bridge / threads / rules) stays as it is; if search misses a
  note we fall back to today's state, nothing is lost.
- The same item is never added TWICE in one session: injected text is written into the
  conversation and re-read on every later turn (30 messages x 800 tokens = 24K of waste).
- Budget: total <= BUDGET characters (hard cap is 10,000 per hook).
- Lesson -> its body is added (short). Note -> only path + the most relevant paragraph.
- A lesson that contains a secret is not added with its body: context ends up in the transcript.
- Lessons that were judged irrelevant/misleading at least twice and never helped are penalised.

Hook use: stdin JSON {prompt, session_id}.   By hand: python recall.py --q "question" [--archive]
          python recall.py rebuild
"""
import json
import math
import os
import re
import sys
import time
import unicodedata

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import lib  # noqa: E402

TOP_K = 3
BUDGET = 4000
MEM_BODY = 700           # lesson body: the rule + its start; Read the file for the rest
NOTE_SNIPPET = 220       # note: path + short excerpt; Read the file for the rest
# Thresholds were re-tuned after paragraph scoring was added: a low floor filtered nothing
# (median top score 51, something was injected on 164/164 messages while only 14 of 73 injected
# lessons helped). 30 / 0.4 kept almost all the hits and cut injected text by 38%.
MIN_SCORE = 30.0
REL_CUT = 0.4            # items below this fraction of the best score are not added
PENALTY = 0.5            # lesson with >=2 irrelevant/misled verdicts and no helped: score x PENALTY
PASSAGE = 400            # passage size (chars). In a long note the one paragraph that answers
ALPHA = 0.5              # the question was drowned by the note's average; weight of the best passage
# Recency: score *= (1-R) + R*0.5^(age/H). Logs (episodic) age fast, notes moderately,
# lessons (rules) not at all: a lesson written months ago is still valid today.
RECENCY = {"log": (0.7, 14.0), "note": (0.3, 60.0), "lesson": (0.0, 1.0)}
KIND_WEIGHT = {"lesson": 2.0, "note": 1.0, "log": 1.0}
CACHE = os.path.join(lib.STATE_DIR, "recall-index.json")
SEEN_DIR = os.path.join(lib.STATE_DIR, "recall-seen")
RECALL_LOG = os.path.join(lib.LOG_DIR, "recall")
FEEDBACK_LOG = os.path.join(lib.LOG_DIR, "lesson-feedback")

SKIP_TOP = {".claude", ".git", "private", "inbox", "node_modules", ".obsidian"}
MEMORY_SEARCHED = {"Decisions.md"}     # the rest of memory/ is already injected at session start
SKIP_NAMES = {"INDEX.md", "README.md", "README.tr.md", "CLAUDE.md", "CHANGELOG.md", "LICENSE.md"}
STOP = set("""the and for with this that from are was were not but you your our can could would
should have has had will just about into over what when where which who why how does did done
its it's i'm there here then than them they their very more most some any all also please
let lets want need make made take look see yes no okay""".split())
# Tokens are cut to STEM characters: a crude suffix strip that helps agglutinative languages
# a lot (Turkish: 4 -> 48% hit rate, 5 -> 45%, 6 -> 43%, uncut -> 37%) and English a little.
STEM = int((lib.config().get("recall") or {}).get("stem", 5))


def fold(s):
    """Lowercase + strip accents, so 'şarj' and 'sarj', 'café' and 'cafe' match."""
    s = unicodedata.normalize("NFKD", s.replace("ı", "i").replace("İ", "I"))
    return "".join(c for c in s if not unicodedata.combining(c)).lower()


def tokens(s):
    out = []
    s = fold(s)
    # "type-c" / "type c" / "typec" are the same thing: also count the joined form
    joined = re.findall(r"[a-z0-9]+[-_ ][a-z0-9]{1,2}\b", s)
    words = re.findall(r"[^\W_]+", s) + [re.sub(r"[-_ ]", "", j) for j in joined]
    for w in words:
        if len(w) < 3 and not w.isdigit():
            continue
        if w in STOP:
            continue
        out.append(w[:STEM])
    return out


def front(text):
    """(frontmatter dict, body) - simple `key: value` lines only."""
    return lib.frontmatter(text)


def sources(archive=False):
    """(id, kind, path): lessons, notes anywhere in the folder, logs."""
    if os.path.isdir(lib.LESSONS_DIR):
        for f in sorted(os.listdir(lib.LESSONS_DIR)):
            if f.endswith(".md") and f not in SKIP_NAMES:
                yield f[:-3], "lesson", os.path.join(lib.LESSONS_DIR, f)
    for dp, dn, fn in os.walk(lib.ROOT):
        rel = os.path.relpath(dp, lib.ROOT).replace("\\", "/")
        top = rel.split("/")[0]
        if rel == ".":
            dn[:] = [d for d in dn if d not in SKIP_TOP and not d.startswith(".")]
            fn = [f for f in fn if f not in SKIP_NAMES]
        elif top == "memory":
            # archive is not auto-injected: an archived capture was once added 19 times and
            # never used. Deep search: --q "..." --archive
            dn[:] = ["archive"] if (rel == "memory" and archive) else ([] if rel == "memory" else dn)
            if rel == "memory":
                fn = [f for f in fn if f in MEMORY_SEARCHED]
        dn[:] = [d for d in dn if not d.startswith(".")]
        kind = "log" if top == "log" else "note"
        for f in fn:
            if f.endswith(".md") and f not in SKIP_NAMES:
                yield unicodedata.normalize("NFC", f[:-3]), kind, os.path.join(dp, f)


DATE_RE = re.compile(r"(\d{4})-?(\d{2})-?(\d{2})")


def note_date(path, text):
    """Day number of a note: frontmatter modified > created > file name > mtime.
    mtime alone is unreliable (git checkout / cloud sync reset it to today)."""
    fm = text[:1500] if text.startswith("---") else ""
    m = None
    for key in ("modified", "created"):
        m = re.search(r"^\s*%s:\s*\"?(\d{4})-(\d{2})-(\d{2})" % key, fm, re.M)
        if m:
            break
    m = m or DATE_RE.match(os.path.basename(path))
    if m:
        try:
            return time.mktime(time.strptime("-".join(m.groups()), "%Y-%m-%d")) / 86400
        except (ValueError, OverflowError):
            pass
    try:
        return os.path.getmtime(path) / 86400
    except OSError:
        return time.time() / 86400


def passages(body):
    out, cur = [], ""
    for para in re.split(r"\n\s*\n", body):
        if cur and len(cur) + len(para) > PASSAGE:
            out.append(cur)
            cur = ""
        cur += "\n\n" + para
    if cur.strip():
        out.append(cur)
    res = []
    for p in out:
        tf = {}
        for tok in tokens(p):
            tf[tok] = tf.get(tok, 0) + 1
        if tf:
            res.append(tf)
    return res


def build_index(archive=False):
    docs = []
    for doc_id, kind, path in sources(archive):
        text = lib.read_text(path, "")
        if not text.strip():
            continue
        meta, body = front(text)
        if meta.get("visibility", "").lower() == "private":
            continue   # never auto-injected or searched; opened only on explicit request
        body = re.sub(r"~~[^~\n]+~~", " ", body)   # struck-through (superseded) text must not come back as current
        title = meta.get("name") or meta.get("title") or doc_id
        desc = meta.get("description", "")
        tf = {}
        for t, w in ((title + " " + doc_id, 3), (desc, 2), (body[:20000], 1)):   # field weights
            for tok in tokens(t):
                tf[tok] = tf.get(tok, 0) + w
        docs.append({"id": doc_id, "kind": kind, "path": path, "title": title, "desc": desc, "tf": tf,
                     "len": sum(tf.values()), "ps": passages(body[:20000]), "date": note_date(path, text)})
    # BM25 statistics exclude logs: dozens of daily logs shifted idf and spoiled lesson/note ranking
    df, pdf, pn, plen = {}, {}, 0, 0
    base = [d for d in docs if d["kind"] != "log"]
    for d in base:
        for t in d["tf"]:
            df[t] = df.get(t, 0) + 1
        for p in d["ps"]:
            pn += 1
            plen += sum(p.values())
            for t in p:
                pdf[t] = pdf.get(t, 0) + 1
    return {"docs": docs, "df": df, "n": len(base), "pdf": pdf, "pn": pn, "pavg": plen / max(1, pn),
            "avg": sum(d["len"] for d in base) / max(1, len(base)), "built": time.time(), "root": lib.ROOT}


def newest_mtime():
    m = 0.0
    for _, _, path in sources():
        try:
            m = max(m, os.path.getmtime(path))
        except OSError:
            pass
    return m


def load_index():
    idx = lib.read_json(CACHE)
    if idx.get("root") == lib.ROOT and idx.get("built", 0) >= newest_mtime() and idx.get("docs") is not None:
        return idx
    idx = build_index()
    try:
        lib.write_text(CACHE, json.dumps(idx, ensure_ascii=False))
    except OSError:
        pass
    return idx


def penalised():
    """Lessons with >=2 irrelevant/misled verdicts and not a single helped."""
    bad, good = {}, set()
    if os.path.isdir(FEEDBACK_LOG):
        for dp, _, fn in os.walk(FEEDBACK_LOG):
            for f in fn:
                for row in lib.read_jsonl(os.path.join(dp, f)):
                    if row.get("verdict") == "helped":
                        good.add(row.get("lesson"))
                    elif row.get("verdict") in ("irrelevant", "misled"):
                        bad[row.get("lesson")] = bad.get(row.get("lesson"), 0) + 1
    return {k for k, v in bad.items() if v >= 2 and k not in good}


def recency(d, now_day):
    r, h = RECENCY.get(d["kind"], (0.0, 1.0))
    if not r:
        return 1.0
    return (1 - r) + r * 0.5 ** (max(0.0, now_day - d.get("date", now_day)) / h)


def search(idx, query, k1=1.4, b=0.75, now=None):
    now_day = (now or time.time()) / 86400
    q = set(tokens(query))
    if not q or not idx.get("docs"):
        return []
    pen = penalised()
    scored = []
    for d in idx["docs"]:
        s, matched = 0.0, 0
        for t in q:
            f = d["tf"].get(t)
            if not f:
                continue
            matched += 1
            n_t = idx["df"].get(t, 0)
            idf = math.log(1 + (idx["n"] - n_t + 0.5) / (n_t + 0.5))
            s += idf * f * (k1 + 1) / (f + k1 * (1 - b + b * d["len"] / max(1.0, idx["avg"])))
        if s > 0 and ALPHA and d.get("ps"):
            best = 0.0
            for p in d["ps"]:
                plen = sum(p.values())
                ps = 0.0
                for t in q:
                    f = p.get(t)
                    if f:
                        p_t = idx["pdf"].get(t, 0)
                        idf = math.log(1 + (idx["pn"] - p_t + 0.5) / (p_t + 0.5))
                        ps += idf * f * (k1 + 1) / (f + k1 * (1 - b + b * plen / max(1.0, idx["pavg"])))
                best = max(best, ps)
            s += ALPHA * best
        # a single-word coincidence is not a reason to inject (unless the question is one word)
        if s > 0 and matched >= min(2, len(q)):
            s *= KIND_WEIGHT.get(d["kind"], 1.0) * recency(d, now_day)
            if d["kind"] == "lesson" and d["id"] in pen:
                s *= PENALTY
            scored.append((s, d))
    scored.sort(key=lambda x: -x[0])
    return scored


def best_paragraph(path, query):
    _, body = front(lib.read_text(path, ""))
    q = set(tokens(query))
    paras = [p.strip() for p in re.split(r"\n\s*\n", body) if p.strip()]
    if not paras:
        return ""
    return max(paras, key=lambda p: len(q & set(tokens(p))))[:NOTE_SNIPPET]


def min_score(n_docs):
    """MIN_SCORE was tuned on a few hundred documents. BM25 idf grows with the corpus, so in a
    young folder the same match scores several times lower: scale the floor down with size."""
    return MIN_SCORE * min(1.0, math.log(1 + max(1, n_docs)) / math.log(1 + 200))


def select(hits, seen=(), n_docs=200):
    if not hits:
        return []
    top = hits[0][0]
    floor = min_score(n_docs)
    out = []
    for score, d in hits:
        if score < floor or score < top * REL_CUT or len(out) >= TOP_K:
            break
        if d["id"] not in seen:
            out.append((score, d))
    return out


def render(chosen, query, budget=BUDGET):
    parts, used = [], 0
    for _, d in chosen:
        rel = os.path.relpath(d["path"], lib.ROOT).replace("\\", "/")
        if d["kind"] == "lesson":
            _, body = front(lib.read_text(d["path"], ""))
            if lib.has_secret(body):
                block = "### lesson: %s — %s\n(body withheld: it contains a secret. Read %s if needed.)" % (
                    d["id"], d["desc"], rel)
            else:
                block = "### lesson: %s — %s\n%s" % (d["id"], d["desc"], body.strip()[:MEM_BODY])
        else:
            block = "### %s: %s\n%s" % (d["kind"], rel, best_paragraph(d["path"], query))
        if used + len(block) > budget:
            break
        parts.append(block)
        used += len(block) + 2
    return "\n\n".join(parts)


def hook():
    data = lib.read_hook_input()
    prompt = str(data.get("prompt") or "")
    if len(prompt.strip()) < 8 or lib.already_invoked():
        return
    sid = lib.session_id(data)
    seen_path = os.path.join(SEEN_DIR, sid + ".json")
    seen = set(lib.read_json(seen_path, []))
    budget = (lib.config().get("budgets") or {}).get("recall", BUDGET)
    idx = load_index()
    chosen = select(search(idx, prompt), seen, idx.get("n", 0))
    text = render(chosen, prompt, budget) if chosen and budget > 0 else ""
    if not text:
        return
    ids = [d["id"] for _, d in chosen]
    lib.write_json(seen_path, sorted(seen | set(ids)))
    lib.append_jsonl(os.path.join(RECALL_LOG, lib.month(), lib.machine_name() + ".jsonl"),
                     {"ts": time.strftime("%Y-%m-%dT%H:%M:%S"), "session": sid,
                      "lessons": [d["id"] for _, d in chosen if d["kind"] == "lesson"],
                      "notes": [d["id"] for _, d in chosen if d["kind"] != "lesson"],
                      "top": round(chosen[0][0], 1)})
    lib.emit("UserPromptSubmit", "[Recall] Notes that may be relevant to this message (local search, "
             "automatic; ignore if unrelated):\n\n" + text)


def main(argv):
    if argv and argv[0] == "rebuild":
        idx = build_index()
        lib.write_text(CACHE, json.dumps(idx, ensure_ascii=False))
        print("indexed %d documents" % len(idx["docs"]))
        return 0
    if "--q" in argv:
        q = lib.arg(argv, "--q", "")
        idx = build_index(archive=True) if "--archive" in argv else load_index()
        print("floor %.1f (%d documents)" % (min_score(idx.get("n", 0)), idx.get("n", 0)))
        for score, d in search(idx, q)[:10]:
            print("%6.1f  %-7s %s" % (score, d["kind"], os.path.relpath(d["path"], lib.ROOT)))
        return 0
    return lib.safe_main("recall", hook)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
