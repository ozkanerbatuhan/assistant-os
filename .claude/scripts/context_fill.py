"""Context-fill reminder (Stop hook).

Why: long sessions are the ones that end without a memory update — the context gets compacted or
the window closes before anyone writes Last-Session. CLAUDE.md says "do not leave progress for the
end", but nothing reminded the assistant while it was deep in work.

How: on Stop, read the TAIL of the transcript and take the context size of the last main-agent
message (input + cache_creation + cache_read tokens). The first time it passes FIRST, and then
every +REPEAT, the turn is held with `decision: block` and the assistant writes a work-log record
and an interim Last-Session line (or says "records are current"). `stop_hook_active` true never
triggers (no loop). Only numbers are stored, never content.

Thresholds come from measuring a few hundred real sessions: a session starts around 80k tokens,
the median peak is ~175k, the 75th percentile ~295k.
Off: env ASSISTANT_NO_CONTEXT_FILL=1, or put [no-save] in a message.
"""
import hashlib
import json
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import lib  # noqa: E402

FIRST = int(os.environ.get("ASSISTANT_CONTEXT_FIRST") or 200000)
REPEAT = int(os.environ.get("ASSISTANT_CONTEXT_REPEAT") or 100000)
TAIL_BYTES = 400000
STATE = os.path.join(lib.STATE_DIR, "context-fill")
TTL = 24 * 3600
OPT_OUT = "[no-save]"

REASON = ("[Context %dk] This session is long; an interruption would lose its progress. If this turn "
          "produced meaningful work, record it now: `python .claude/scripts/work_log.py add --summary "
          "\"...\" --ref <path>` and one interim line in this session's section of "
          "`memory/Last-Session.md`. If there is nothing new to record, just say \"records are "
          "current\" and stop. Do not explain this to the user at length.")


def tokens_from_tail(path, session):
    """Context tokens of the last main-agent assistant message; 0 after a compact boundary or an
    opt-out message."""
    try:
        size = os.path.getsize(path)
        with open(path, "rb") as f:
            f.seek(max(0, size - TAIL_BYTES))
            raw = f.read().decode("utf-8", errors="replace")
    except OSError:
        return 0
    tokens = 0
    # Walk back from the end: take the newest assistant usage, then keep going until the user
    # message that started this turn, so an opt-out in it is seen. (Tool results are "user" rows
    # without text and do not end the walk.)
    for line in reversed(raw.splitlines()):
        try:
            row = json.loads(line)
        except ValueError:
            continue
        if not isinstance(row, dict) or row.get("isSidechain"):
            continue
        if session and row.get("sessionId") not in (None, session):
            continue
        if row.get("type") == "system" and row.get("subtype") == "compact_boundary":
            return tokens
        if row.get("type") == "user":
            c = (row.get("message") or {}).get("content")
            text = c if isinstance(c, str) else " ".join(
                p.get("text", "") for p in (c or []) if isinstance(p, dict) and p.get("type") == "text")
            if OPT_OUT in text:
                return 0
            if text.strip() and tokens:
                return tokens
            continue
        if not tokens and row.get("type") == "assistant" and not row.get("isApiErrorMessage"):
            u = (row.get("message") or {}).get("usage") or {}
            tokens = sum(u.get(k) or 0 for k in ("input_tokens", "cache_creation_input_tokens",
                                                  "cache_read_input_tokens") if isinstance(u.get(k), int))
    return tokens


def state_path(session):
    return os.path.join(STATE, hashlib.sha256(session.encode("utf-8")).hexdigest()[:24] + ".json")


def cleanup():
    now = time.time()
    try:
        for n in os.listdir(STATE):
            p = os.path.join(STATE, n)
            if now - os.path.getmtime(p) > TTL:
                os.remove(p)
    except OSError:
        pass


def decide(payload):
    """Stop-hook output (dict) when a reminder is due, else None."""
    if os.environ.get("ASSISTANT_NO_CONTEXT_FILL") == "1" or payload.get("stop_hook_active") is True:
        return None
    session = payload.get("session_id")
    path = payload.get("transcript_path")
    if not isinstance(session, str) or not session or not path:
        return None
    tokens = tokens_from_tail(path, session)
    if not tokens:
        return None
    sp = state_path(session)
    st = lib.read_json(sp)
    last = st.get("last_reminded_tokens")
    threshold = FIRST if not last else last + REPEAT
    if last and tokens < last - REPEAT:   # context dropped (compacted): start over
        threshold, st = FIRST, {}
    if tokens < threshold:
        return None
    lib.write_json(sp, {"last_reminded_tokens": tokens, "at": int(time.time()),
                        "count": int(st.get("count", 0)) + 1})
    cleanup()
    return {"decision": "block", "reason": REASON % (tokens // 1000)}


def main():
    try:
        payload = json.loads(sys.stdin.buffer.read().decode("utf-8", errors="replace") or "{}")
    except ValueError:
        return
    try:
        out = decide(payload) if isinstance(payload, dict) else None
    except Exception as e:  # fail open: a reminder never breaks a session
        try:
            lib.write_health("context_fill", False, str(e)[:200])
        except Exception:
            pass
        return
    if out:
        sys.stdout.write(json.dumps(out, ensure_ascii=False))


if __name__ == "__main__":
    main()
