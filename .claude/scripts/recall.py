"""UserPromptSubmit hook: adds the lessons and notes relevant to the message to the context.
Fully local (BM25), no model call, sends nothing anywhere.

Design decisions (each one measured on real messages before it was kept):
- ADD ONLY. Session-start context (bridge / threads / rules) stays as it is; if search misses a
  note we fall back to today's state, nothing is lost.
- The same item is never added TWICE in one session: injected text is written into the
  conversation and re-read on every later turn (30 messages x 800 tokens = 24K of waste).
- Budget: total <= BUDGET characters (hard cap is 10,000 per hook).
- Lesson -> its body is added (short). Note -> only path + the most relevant paragraph.
- A lesson or note that contains a secret is not added with its text: context ends up in the transcript.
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
INDEX_VERSION = 4        # raise when tokens() or indexed doc fields change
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
# The same for Chinese. A run of characters is split at these before it is cut into pairs, so
# they leave no pairs with their neighbours either. A longer word stands before its parts. The
# brackets keep words that only contain one of these: 所有权, 目的 (but not 项目的), 了解, 出现在.
CJK_STOP = re.compile("|".join("""为什么 為什麼 什么 什麼 怎么样 怎麼樣 怎么 怎麼 怎样 怎樣 这个 這個 那个 那個 这些 這些
那些 这里 這裡 那里 那裡 我们 我們 你们 你們 他们 他們 其他 其它 可以 没有 沒有 需要 应该 應該 已经 已經
(?<![出发發实實表体體])(?:现在|現在) 所有(?![权權者制]) 如果 因为 因為 所以
但是 还是 還是 就是 不是 是否 一个 一個 一下 继续 繼續 谢谢 謝謝 知道 看看 觉得 覺得
(?<!目)的(?![确確]) (?<=[项項题題栏欄数數节節条條]目)的 (?<!完)了(?![解结結]) 吗 嗎 呢 (?<![酒网網])吧 啊 是
我 你 您 (?<!吉)他 她 它 这 這 那""".split()))
# Tokens are cut to STEM characters: a crude suffix strip that helps agglutinative languages
# a lot (Turkish: 4 -> 48% hit rate, 5 -> 45%, 6 -> 43%, uncut -> 37%) and English a little.
STEM = int((lib.config().get("recall") or {}).get("stem", 5))


# Chinese and Japanese have no spaces between words: Han, hiragana and katakana, as fold() leaves them.
CJK_RUN = re.compile("[\u3005-\u3007\u3041-\u3096\u309d\u309e\u30a1-\u30fa\u30fc-\u30fe"
                     "\u3400-\u4dbf\u4e00-\u9fff\U00020000-\U0003ffff]+")
KATAKANA = re.compile("[\u30a1-\u30fe]+")
PARTICLE = re.compile("[をのはかにてとも]")      # が and で are か and て after fold()
HIRAGANA_PAIR = re.compile("[\u3041-\u309e]{2}")


def fold(s):
    """Lowercase + strip accents, so 'şarj' and 'sarj', 'café' and 'cafe' match."""
    s = unicodedata.normalize("NFKD", s.replace("ı", "i").replace("İ", "I"))
    return "".join(c for c in s if not unicodedata.combining(c)).lower()


def cjk_parts(s):
    """The Chinese and Japanese stretches of folded text, without the words in CJK_STOP."""
    return [part for run in CJK_RUN.findall(s) for part in CJK_STOP.split(run)]


def count_words(found, parts, limit):
    """How many words the found tokens of a question stand for. Pairs overlap, so one word gives
    several: '数据库' two, 'データベース' five. Pairs that share a character count once, and so
    does a stretch of katakana. A pair with a particle ('の設', '定を') is no word of its own.
    At most `limit`, where the
    count stops: a pasted text can be long."""
    words = {t for t in found if not CJK_RUN.match(t)}
    for part in parts:
        i = 0
        while i < len(part) - 1 and len(words) < limit:
            pair = part[i:i + 2]
            if pair not in found or PARTICLE.search(pair):
                i += 1
                continue
            words.add(pair)
            i += 2
            if KATAKANA.match(pair[1]):
                i = KATAKANA.match(part, i - 1).end()
    return min(limit, len(words))


def tokens(s):
    s = fold(s)
    # Overlapping pairs of characters find a word without a dictionary: '数据库' -> '数据', '据库'.
    # Pairs of hiragana only are left out: they are mostly grammar ('ください', 'します').
    out = [part[i:i + 2] for part in cjk_parts(s) for i in range(len(part) - 1)
           if not HIRAGANA_PAIR.match(part, i)]
    s = CJK_RUN.sub("\n", s)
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


def _file_sig(path):
    try:
        st = os.stat(path)
        return [st.st_mtime_ns, st.st_size]
    except OSError:
        return None


def _index_doc(doc_id, kind, path):
    text = lib.read_text(path, "")
    if not text.strip():
        return None
    meta, body = front(text)
    if meta.get("visibility", "").lower() == "private":
        return None   # never auto-injected or searched; opened only on explicit request
    body = re.sub(r"~~[^~\n]+~~", " ", body)   # struck-through (superseded) text must not come back as current
    title = meta.get("name") or meta.get("title") or doc_id
    desc = meta.get("description", "")
    tf = {}
    for t, w in ((title + " " + doc_id, 3), (desc, 2), (body[:20000], 1)):   # field weights
        for tok in tokens(t):
            tf[tok] = tf.get(tok, 0) + w
    doc = {"id": doc_id, "kind": kind, "path": path, "title": title, "desc": desc, "tf": tf,
           "len": sum(tf.values()), "ps": passages(body[:20000]), "date": note_date(path, text)}
    if meta.get("valid_to"):
        doc["valid_to"] = meta["valid_to"]
    machines = lib.parse_machines(meta.get("machines"))
    if machines:
        doc["machines"] = machines
    return doc


def _apply_doc_stats(df, pdf, totals, doc, sign):
    # BM25 statistics exclude logs: dozens of daily logs shifted idf and spoiled lesson/note ranking
    if doc["kind"] == "log":
        return
    totals[0] += sign
    totals[1] += sign * doc["len"]
    for t in doc["tf"]:
        val = df.get(t, 0) + sign
        if val > 0:
            df[t] = val
        else:
            df.pop(t, None)
    for p in doc["ps"]:
        totals[2] += sign
        totals[3] += sign * sum(p.values())
        for t in p:
            val = pdf.get(t, 0) + sign
            if val > 0:
                pdf[t] = val
            else:
                pdf.pop(t, None)


def _finalize_index(docs, files, df, pdf, totals):
    n, tlen, pn, plen = totals
    return {"version": INDEX_VERSION, "docs": docs, "files": files, "df": df, "n": n, "tlen": tlen,
            "pdf": pdf, "pn": pn, "plen": plen, "pavg": plen / max(1, pn),
            "avg": tlen / max(1, n), "built": time.time(), "root": lib.ROOT}


def _valid_index(idx):
    return (isinstance(idx, dict)
            and idx.get("version") == INDEX_VERSION
            and idx.get("root") == lib.ROOT
            and isinstance(idx.get("docs"), list)
            and isinstance(idx.get("files"), dict)
            and isinstance(idx.get("df"), dict)
            and isinstance(idx.get("pdf"), dict)
            and all(type(idx.get(k)) is int and idx[k] >= 0 for k in ("n", "tlen", "pn", "plen")))


def build_index(archive=False):
    docs, files, df, pdf, totals = [], {}, {}, {}, [0, 0, 0, 0]
    for doc_id, kind, path in sources(archive):
        sig = _file_sig(path)
        if sig is None:
            continue
        files[path] = sig
        doc = _index_doc(doc_id, kind, path)
        if doc is not None:
            docs.append(doc)
            _apply_doc_stats(df, pdf, totals, doc, 1)
    return _finalize_index(docs, files, df, pdf, totals)


def update_index(idx, archive=False):
    """Update `idx` in place for added, edited, deleted or moved files.
    Returns `(index, changed)`. Falls back to a full rebuild on older/malformed indexes."""
    if not _valid_index(idx):
        return build_index(archive), True
    old_files = idx["files"]
    current_sources, current_files = [], {}
    for doc_id, kind, path in sources(archive):
        sig = _file_sig(path)
        if sig is None:
            continue
        current_sources.append((doc_id, kind, path))
        current_files[path] = sig
    if current_files == old_files:
        return idx, False
    old_docs = {(d["path"], d["kind"]): d for d in idx["docs"]}
    old_doc_paths = {d["path"] for d in idx["docs"]}
    current_meta = {(path, kind): doc_id for doc_id, kind, path in current_sources}
    df = dict(idx["df"])
    pdf = dict(idx["pdf"])
    totals = [idx["n"], idx["tlen"], idx["pn"], idx["plen"]]
    for (path, kind), old_doc in old_docs.items():
        if (current_meta.get((path, kind)) != old_doc.get("id")
                or old_files.get(path) != current_files.get(path)):
            _apply_doc_stats(df, pdf, totals, old_doc, -1)
    docs = []
    for doc_id, kind, path in current_sources:
        if old_files.get(path) == current_files[path]:
            old_doc = old_docs.get((path, kind))
            if old_doc is not None and old_doc.get("id") == doc_id:
                docs.append(old_doc)
                continue
            if path in old_files and path not in old_doc_paths:
                continue   # previously skipped (empty or visibility: private)
        doc = _index_doc(doc_id, kind, path)
        if doc is not None:
            docs.append(doc)
            _apply_doc_stats(df, pdf, totals, doc, 1)
    return _finalize_index(docs, current_files, df, pdf, totals), True


def load_index():
    idx, changed = update_index(lib.read_json(CACHE))
    if changed:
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
    parts = cjk_parts(fold(query))
    need = count_words(q, parts, 2)
    pen = penalised()
    scored = []
    for d in idx["docs"]:
        s, matched = 0.0, q.intersection(d["tf"])
        for t in matched:
            f = d["tf"][t]
            n_t = idx["df"].get(t, 0)
            idf = math.log(1 + (idx["n"] - n_t + 0.5) / (n_t + 0.5))
            s += idf * f * (k1 + 1) / (f + k1 * (1 - b + b * d["len"] / max(1.0, idx["avg"])))
        if s > 0 and ALPHA and d.get("ps"):
            best = 0.0
            for p in d["ps"]:
                plen = sum(p.values())
                ps = 0.0
                for t in matched.intersection(p):
                    f = p[t]
                    p_t = idx["pdf"].get(t, 0)
                    idf = math.log(1 + (idx["pn"] - p_t + 0.5) / (p_t + 0.5))
                    ps += idf * f * (k1 + 1) / (f + k1 * (1 - b + b * plen / max(1.0, idx["pavg"])))
                best = max(best, ps)
            s += ALPHA * best
        # a single-word coincidence is not a reason to inject (unless the question is one word)
        if s > 0 and count_words(matched, parts, need) >= need:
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


def select(hits, seen=(), n_docs=200, today_str=None, machine=None):
    # Check expiry and machine at selection time (never at index build time, since
    # the cached index can outlive valid_to) and before computing `top`, so an
    # inactive hit cannot crowd out a valid one via REL_CUT.
    active = [
        (score, d) for score, d in hits
        if not lib.lesson_inactive_reasons(d, today_str=today_str, current_machine=machine)
    ]
    if not active:
        return []
    top = active[0][0]
    floor = min_score(n_docs)
    out = []
    for score, d in active:
        if score < floor or score < top * REL_CUT or len(out) >= TOP_K:
            break
        if d["id"] not in seen:
            out.append((score, d))
    return out


def render(chosen, query, budget=BUDGET):
    parts, used = [], 0
    for _, d in chosen:
        rel = os.path.relpath(d["path"], lib.ROOT).replace("\\", "/")
        _, body = front(lib.read_text(d["path"], ""))
        withheld = "(body withheld: it contains a secret. Read %s if needed.)" % rel if lib.has_secret(body) else ""
        if d["kind"] == "lesson":
            block = "### lesson: %s — %s\n%s" % (d["id"], d["desc"], withheld or body.strip()[:MEM_BODY])
        elif withheld:
            block = "### %s: %s\n%s" % (d["kind"], rel, withheld)
        else:
            block = "### %s: %s\n%s" % (d["kind"], rel, best_paragraph(d["path"], query))
        if used + len(block) > budget:
            break
        parts.append(block)
        used += len(block) + 2
    return "\n\n".join(parts)


def too_short(prompt):
    """Under 8 characters there is nothing to search for. A Chinese or Japanese one says about as
    much as two letters, so it counts twice: '数据库怎么备份' is a whole question."""
    prompt = prompt.strip()
    return len(prompt) + sum(len(run) for run in CJK_RUN.findall(prompt)) < 8


def hook():
    data = lib.read_hook_input()
    prompt = str(data.get("prompt") or "")
    if too_short(prompt) or lib.already_invoked():
        return
    sid = lib.session_id(data)
    seen_path = lib.seen_path("recall-seen", data)
    raw = lib.read_json(seen_path, [])
    seen = {x for x in raw if isinstance(x, str)} if isinstance(raw, list) else set()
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
            reasons = lib.lesson_inactive_reasons(d)
            mark = " (%s)" % ", ".join(reasons) if reasons else ""
            print("%6.1f  %-7s %s%s" % (score, d["kind"], os.path.relpath(d["path"], lib.ROOT), mark))
        return 0
    return lib.safe_main("recall", hook)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
