#!/usr/bin/env python3
"""Time and token cost of the agents a topic ran, read from Claude Code's session transcripts.

    usage.py open <home> <topic> --task <id> --role <role> --session <uuid>
    usage.py record <home> <topic> --task <id> --role <role> --work <work file>
    usage.py orchestrator <home> <topic>
    usage.py summary <home> <topic> [--json]

Every run of an agent is one line of `<home>/.the-factory/<topic>/usage.jsonl`. The orchestrator writes it through
this script and nothing else does. `open` notes a pane agent's session id when it starts. `record` reads the
finished agent's transcript: the pane session named by its `open` line, else the newest in-process subagent of this
session (`$CLAUDE_CODE_SESSION_ID`) whose type is `the-factory:<role>` and whose prompt names the work file.
`orchestrator` records the main session itself: the replies that began after the last one it counted for this topic;
its first call for a session only opens that window. `summary` prints the totals for the report.

Each reply is counted once (a transcript repeats a reply on one line per content block). The cost is an estimate
from list prices, not a bill: the PRICES table, and for a Claude model it does not know, the public pricing page
(cached; a failed lookup only leaves the price unknown). A reply whose model or speed has no known price adds its
tokens but no cost, and the run says how many replies were left unpriced. Standard library only. Exits 1 when it
could not record.
"""
import argparse
import glob
import json
import os
import re
import sys
import tempfile
import time
import urllib.request
from datetime import datetime, timezone

# USD per million tokens: [input, 5-minute cache write, 1-hour cache write, cache read, output].
# Source: https://platform.claude.com/docs/en/about-claude/pricing, checked 2026-12-22. A model missing here is
# looked up on that page (`price_of`); one missing there too gets no estimate: an empty cost beats a guessed one.
PRICES_CHECKED = "2026-12-22"
_OPUS4 = [5, 6.25, 10, 0.5, 25]
_SONNET4 = [3, 3.75, 6, 0.3, 15]
PRICES = {
    "claude-fable-5-2": [8, 10, 16, 0.2, 40],
    "claude-mythos-5-2": [8, 10, 16, 0.2, 40],
    "claude-fable-5-1": [10, 12.5, 20, 0.25, 50],
    "claude-mythos-5-1": [10, 12.5, 20, 0.25, 50],
    "claude-fable-5": [10, 12.5, 20, 1, 50],
    "claude-mythos-5": [10, 12.5, 20, 1, 50],
    "claude-opus-5-6": [4, 5, 8, 0.2, 20],
    "claude-opus-5-5": [4, 5, 8, 0.2, 20],
    "claude-opus-5": _OPUS4,
    "claude-opus-4-8": _OPUS4,
    "claude-opus-4-7": _OPUS4,
    "claude-opus-4-6": _OPUS4,
    "claude-opus-4-5": _OPUS4,
    "claude-sonnet-5-6": [2, 2.5, 4, 0.1, 10],
    "claude-sonnet-5-5": [2, 2.5, 4, 0.1, 10],
    "claude-sonnet-5": [2, 2.5, 4, 0.2, 10],
    "claude-sonnet-4-6": _SONNET4,
    "claude-sonnet-4-5": _SONNET4,
    "claude-haiku-5-5": [0.1, 0.125, 0.2, 0.01, 0.5],
    "claude-haiku-4-5": [1, 1.25, 2, 0.1, 5],
}
# Haiku 5.5 bills a request whose prompt (input, cache writes and reads) is over 100,000 tokens at these prices.
HAIKU_55_LONG = [0.5, 0.625, 1, 0.05, 2.5]
# Fast mode doubles every price of the models that offer it (caching multipliers apply on top).
FAST = {"claude-fable-5-2", "claude-mythos-5-2", "claude-opus-5-6", "claude-opus-5-5", "claude-opus-5"}
WEB_SEARCH_USD = 10 / 1000

PRICES_URL = "https://platform.claude.com/docs/en/about-claude/pricing.md"
PRICES_HEADER = "| Model | Base input tokens | 5m cache writes | 1h cache writes | Cache hits and refreshes | Output tokens |"
# A model row of that table. A link in parentheses after the name (availability) is fine. Any other note, such as
# "(for prompts over 100,000 tokens)", means the model has more than one price, so the row does not match.
PRICES_ROW = re.compile(r"\| Claude ([A-Z][a-z]+) (\d+(?:\.\d+)?)(?: \(\[[^|]*\))? \|"
                        + r" \$(\d+(?:\.\d+)?) / MTok(?:<sup>\d+</sup>)? \|" * 5 + r"\s*$")
LOOKUP_RETRY = 3600  # seconds before the page is read again for a model it did not give a price for

TOKEN_KEYS = ("input", "cache_write", "cache_read", "output")


def model_id(model):
    return re.sub(r"-\d{8}$", "", re.sub(r"\[.*\]$", "", model or ""))


def parse_prices(text):
    """The pricing page's table as {model id: prices}. Empty when its columns are not the ones PRICES has."""
    found, lines = {}, iter(text.splitlines())
    if not any(row.strip() == PRICES_HEADER for row in lines):
        return found
    for row in lines:  # goes on after the header
        if not row.startswith("|"):
            break
        m = PRICES_ROW.match(row)
        if m:
            found["claude-%s-%s" % (m.group(1).lower(), m.group(2).replace(".", "-"))] = [float(x) for x in m.groups()[2:]]
    return found


def fetch_prices():
    # The site answers 403 to urllib's default client name, so the request says which tool it is, and nothing else.
    req = urllib.request.Request(PRICES_URL, headers={"User-Agent": "the-factory-usage"})
    with urllib.request.urlopen(req, timeout=5) as r:
        return parse_prices(r.read(2_000_000).decode("utf-8", "replace"))


def cache_path():
    return os.path.join(os.environ.get("XDG_CACHE_HOME") or os.path.expanduser("~/.cache"), "the-factory", "prices.json")


_looked_up = None  # the cache file's content, read once per process


def price_of(mid):
    """Prices of a model id: the table's, else the pricing page's, else None. The page is read only for a Claude
    model the table and the cache do not have, and at most once per LOOKUP_RETRY, whatever came of it."""
    global _looked_up
    if mid in PRICES or not mid.startswith("claude-"):
        return PRICES.get(mid)
    if _looked_up is None:
        try:
            with open(cache_path(), encoding="utf-8") as f:
                d = json.load(f)
            _looked_up = {"tried": float(d["tried"]), "models": {
                k: [float(x) for x in v] for k, v in d["models"].items() if len(v) == 5}}
        except (OSError, ValueError, TypeError, KeyError, AttributeError):
            _looked_up = {"tried": 0.0, "models": {}}
    if mid not in _looked_up["models"] and abs(time.time() - _looked_up["tried"]) > LOOKUP_RETRY:
        _looked_up["tried"] = time.time()
        try:
            _looked_up["models"].update(fetch_prices())
        except Exception:  # offline, timeout, bad certificate, bad reply: recording a run must not fail over a price
            pass
        try:
            os.makedirs(os.path.dirname(cache_path()), exist_ok=True)
            write_rows(cache_path(), [_looked_up])
        except OSError:
            pass
    return _looked_up["models"].get(mid)


def reply_tokens(u):
    cc = u.get("cache_creation") or {}
    split5, split1 = cc.get("ephemeral_5m_input_tokens"), cc.get("ephemeral_1h_input_tokens")
    writes = u.get("cache_creation_input_tokens") or (split5 or 0) + (split1 or 0)
    if (split5 is not None or split1 is not None) and (split5 or 0) + (split1 or 0) == writes:
        w5, w1 = split5 or 0, split1 or 0
    else:
        w5, w1 = writes, 0  # no usable split: count the writes as 5-minute ones, the cheaper kind
    return {"input": u.get("input_tokens") or 0, "w5": w5, "w1": w1,
            "cache_read": u.get("cache_read_input_tokens") or 0, "output": u.get("output_tokens") or 0}


def reply_cost(model, u):
    """USD for one reply, or None when its price is not known."""
    mid = model_id(model)
    p = price_of(mid)
    if not p:
        return None
    t = reply_tokens(u)
    if mid == "claude-haiku-5-5" and t["input"] + t["w5"] + t["w1"] + t["cache_read"] > 100000:
        p = HAIKU_55_LONG
    if u.get("speed") == "fast":
        if mid not in FAST:
            return None
        p = [x * 2 for x in p]
    searches = (u.get("server_tool_use") or {}).get("web_search_requests") or 0
    return (t["input"] * p[0] + t["w5"] * p[1] + t["w1"] * p[2] + t["cache_read"] * p[3]
            + t["output"] * p[4]) / 1e6 + searches * WEB_SEARCH_USD


def parse_time(s):
    try:
        return datetime.fromisoformat(str(s).replace("Z", "+00:00")).timestamp()
    except ValueError:
        return None


def iso(ts):
    return datetime.fromtimestamp(ts, timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z"


def entries(path):
    with open(path, encoding="utf-8", errors="replace") as f:
        for line in f:
            try:
                d = json.loads(line)
            except ValueError:
                continue
            if isinstance(d, dict):
                yield d


def measure(path, since=None):
    """Tokens, cost and time span of a transcript. With `since`, only the replies that began after it: a reply
    belongs to the time of its first line, so one still being written when a window closes falls into the next
    window whole, and none is counted in two. `last_reply` is where the next window starts."""
    replies, began, first, last, reported = {}, {}, None, None, None
    for d in entries(path):
        if d.get("type") == "cost-state" and since is None:
            reported = d.get("totalCostUSD")  # Claude Code's own total, written when the session ends
            continue
        if d.get("type") not in ("user", "assistant"):
            continue
        if d.get("type") == "assistant":
            reported = None  # a reply after the last total: that total is out of date
        ts = parse_time(d.get("timestamp"))
        if ts is None:
            continue
        msg = d.get("message") or {}
        u = msg.get("usage")
        rid = None
        if d.get("type") == "assistant" and isinstance(u, dict) and msg.get("model") != "<synthetic>":
            rid = msg.get("id") or d.get("uuid")
            began.setdefault(rid, ts)
            if since is not None and began[rid] <= since:
                continue
            replies[rid] = (msg.get("model") or "", u)  # a reply repeats once per content block: last copy wins
        elif since is not None and ts <= since:
            continue
        first = ts if first is None else min(first, ts)
        last = ts if last is None else max(last, ts)
    tokens, models, cost, unpriced, fetched = dict.fromkeys(TOKEN_KEYS, 0), {}, 0.0, 0, {}
    for model, u in replies.values():
        t = reply_tokens(u)
        for k, v in (("input", t["input"]), ("cache_write", t["w5"] + t["w1"]),
                     ("cache_read", t["cache_read"]), ("output", t["output"])):
            tokens[k] += v
        mid = model_id(model) or "unknown"
        models[mid] = models.get(mid, 0) + 1
        c = reply_cost(model, u)
        if c is None:
            unpriced += 1
        else:
            cost += c
            if mid not in PRICES:
                fetched[mid] = price_of(mid)
    return {"start": iso(first) if first else None, "end": iso(last) if last else None,
            "seconds": round(last - first, 1) if first is not None else 0, "replies": len(replies),
            "models": models, "tokens": tokens, "cost_usd": round(cost, 6) if replies and unpriced < len(replies)
            else None, "unpriced_replies": unpriced, "fetched_prices": fetched,
            "reported_cost_usd": round(reported, 6) if isinstance(reported, (int, float)) else None,
            "last_reply": iso(max(began[r] for r in replies)) if replies else None}


# ---------- where the transcripts are ----------

def projects_dir():
    return os.path.join(os.environ.get("CLAUDE_CONFIG_DIR") or os.path.expanduser("~/.claude"), "projects")


def session_transcript(session, root=None):
    found = glob.glob(os.path.join(root or projects_dir(), "*", glob.escape(session) + ".jsonl"))
    return max(found, key=os.path.getmtime) if found else None


def first_prompt(path):
    for d in entries(path):
        if d.get("type") == "user":
            c = (d.get("message") or {}).get("content")
            if isinstance(c, list):
                c = "\n".join(b.get("text", "") for b in c if isinstance(b, dict))
            return c if isinstance(c, str) else ""
    return ""


def subagent_transcript(session, role, work, taken, root=None):
    """The newest subagent transcript of `session` run as the-factory:<role> whose prompt names `work`."""
    main = session_transcript(session, root)
    if not main:
        return None
    best = None
    for path in glob.glob(os.path.join(main[:-len(".jsonl")], "subagents", "agent-*.jsonl")):
        if os.path.abspath(path) in taken:
            continue
        try:
            with open(path[:-len(".jsonl")] + ".meta.json", encoding="utf-8") as f:
                kind = (json.load(f) or {}).get("agentType") or ""
        except (OSError, ValueError):
            kind = ""
        if kind.split(":")[-1] != role or work not in first_prompt(path):
            continue
        when = measure(path)["start"] or ""
        if best is None or when > best[0]:
            best = (when, path)
    return best[1] if best else None


# ---------- usage.jsonl ----------

def usage_path(home, topic):
    return os.path.join(home, ".the-factory", topic, "usage.jsonl")


def read_rows(path):
    try:
        return list(entries(path))
    except OSError:
        return []


def write_rows(path, rows):
    fd, tmp = tempfile.mkstemp(dir=os.path.dirname(path), prefix=".usage-")
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        for r in rows:
            f.write(json.dumps(r, ensure_ascii=False, sort_keys=True) + "\n")
    os.replace(tmp, path)


def current_attempt(home, topic):
    try:
        with open(os.path.join(home, ".the-factory", topic, "STATE.md"), encoding="utf-8") as f:
            m = re.search(r"^attempt:\s*(\d+)", f.read(), re.M)
        return int(m.group(1)) if m else None
    except OSError:
        return None


def topic_dir(home, topic):
    d = os.path.join(home, ".the-factory", topic)
    if not os.path.isdir(d):
        raise SystemExit("usage.py: no topic folder %s" % d)
    return d


def run_row(home, topic, task, role, source, session, path, m):
    return dict(m, kind="run", topic=topic, task=task, role=role, source=source, session=session,
                transcript=path, attempt=current_attempt(home, topic), recorded=iso(time.time()))


def cmd_open(a):
    topic_dir(a.home, a.topic)
    path = usage_path(a.home, a.topic)
    rows = [r for r in read_rows(path) if not (r.get("kind") == "open" and r.get("session") == a.session)]
    rows.append({"kind": "open", "topic": a.topic, "task": a.task, "role": a.role, "source": "pane",
                 "session": a.session, "start": iso(time.time())})
    write_rows(path, rows)
    print("opened %s %s session %s" % (a.task, a.role, a.session))


def cmd_record(a):
    topic_dir(a.home, a.topic)
    path = usage_path(a.home, a.topic)
    rows = read_rows(path)
    recorded = {r.get("session") for r in rows if r.get("kind") == "run" and r.get("source") == "pane"}
    pane = [r for r in rows if r.get("kind") == "open" and r.get("source") == "pane" and r.get("task") == a.task
            and r.get("role") == a.role and r.get("session") not in recorded]
    if pane:
        session, source = pane[-1]["session"], "pane"
        transcript = session_transcript(session, a.projects)
        where = "pane session %s" % session
    else:
        session, source = os.environ.get("CLAUDE_CODE_SESSION_ID") or "", "subagent"
        taken = {os.path.abspath(r["transcript"]) for r in rows if r.get("kind") == "run" and r.get("transcript")}
        transcript = subagent_transcript(session, a.role, a.work, taken, a.projects) if session else None
        where = "a the-factory:%s subagent of session %s naming %s" % (a.role, session or "(no session id)", a.work)
    if not transcript:
        raise SystemExit("usage.py: no transcript found for %s; %s %s not recorded" % (where, a.task, a.role))
    m = measure(transcript)
    # A pane agent is a whole session. Once it has ended, Claude Code's own total for it is exact: it also counts
    # the side calls (titles, web page summaries) that leave no usage in the transcript. Otherwise: the estimate.
    m.update(cost_source="estimate", estimate_usd=m["cost_usd"])
    if source == "pane" and m["reported_cost_usd"] is not None:
        m.update(cost_usd=m["reported_cost_usd"], cost_source="claude-code", fetched_prices={})
    rows = [r for r in rows if not (source == "pane" and r.get("kind") == "open" and r.get("session") == session)]
    rows.append(run_row(a.home, a.topic, a.task, a.role, source, session, transcript, m))
    write_rows(path, rows)
    print(line(a.task, a.role, m))


def cmd_orchestrator(a):
    topic_dir(a.home, a.topic)
    session = a.session or os.environ.get("CLAUDE_CODE_SESSION_ID") or ""
    transcript = session_transcript(session, a.projects) if session else None
    if not transcript:
        raise SystemExit("usage.py: no transcript for this session (%s)" % (session or "no session id"))
    path = usage_path(a.home, a.topic)
    rows = read_rows(path)
    mine = [r for r in rows if r.get("source") == "orchestrator" and r.get("session") == session]
    if not mine:
        rows.append({"kind": "open", "topic": a.topic, "task": "-", "role": "orchestrator",
                     "source": "orchestrator", "session": session, "start": iso(time.time())})
        write_rows(path, rows)
        print("orchestrator window opened for session %s" % session)
        return
    # The next window starts where the last counted reply began, not at this call: the reply that runs this
    # command is not in the transcript yet, and must not fall between two windows.
    since = max(parse_time(r.get("window_end") or r.get("start")) or 0 for r in mine)
    m = measure(transcript, since=since)
    m["cost_source"] = "estimate"
    row = run_row(a.home, a.topic, "-", "orchestrator", "orchestrator", session, transcript, m)
    row.update(window_start=iso(since), window_end=m["last_reply"] or iso(since))
    rows.append(row)
    write_rows(path, rows)
    print(line("orchestrator", "", m))


# ---------- totals ----------

def add_tokens(into, tokens):
    for k in TOKEN_KEYS:
        into[k] += (tokens or {}).get(k) or 0


def summarize(rows):
    """Totals of the `run` lines: overall, per task, per role and per model. Agent time adds parallel runs up;
    `wall` is the span from the first run's start to the last run's end."""
    runs = [r for r in rows if r.get("kind") == "run"]

    def bucket():
        return {"runs": 0, "seconds": 0.0, "cost_usd": None, "unpriced_replies": 0, "replies": 0,
                "tokens": dict.fromkeys(TOKEN_KEYS, 0)}

    def add(b, r):
        b["runs"] += 1
        b["seconds"] = round(b["seconds"] + (r.get("seconds") or 0), 1)
        b["replies"] += r.get("replies") or 0
        b["unpriced_replies"] += r.get("unpriced_replies") or 0
        if r.get("cost_usd") is not None:
            b["cost_usd"] = round((b["cost_usd"] or 0) + r["cost_usd"], 6)
        add_tokens(b["tokens"], r.get("tokens"))

    total, tasks, roles, models, fetched = bucket(), {}, {}, {}, set()
    starts, ends = [], []
    for r in runs:
        add(total, r)
        if r.get("source") != "orchestrator":
            add(tasks.setdefault(r.get("task") or "-", bucket()), r)
        add(roles.setdefault(r.get("role") or "-", bucket()), r)
        for mid, n in (r.get("models") or {}).items():
            models[mid] = models.get(mid, 0) + n
        fetched.update(r.get("fetched_prices") or {})
        if r.get("start"):
            starts.append(r["start"])
        if r.get("end"):
            ends.append(r["end"])
    wall = None
    if starts and ends:
        a, b = parse_time(min(starts)), parse_time(max(ends))
        if a is not None and b is not None:
            wall = {"start": min(starts), "end": max(ends), "seconds": round(b - a, 1)}
    running = [{"task": r.get("task"), "role": r.get("role"), "since": r.get("start")}
               for r in rows if r.get("kind") == "open" and r.get("source") == "pane"]
    return {"total": total, "wall": wall, "tasks": tasks, "roles": roles, "models": models,
            "running": running, "prices_checked": PRICES_CHECKED, "fetched_prices": sorted(fetched)}


def money(v):
    return "–" if v is None else ("$%.2f" % v if v >= 0.995 or v == 0 else "$%.3f" % v)


def duration(s):
    s = int(round(s or 0))
    if s >= 3600:
        return "%dh %02dm" % (s // 3600, s % 3600 // 60)
    return "%dm %02ds" % (s // 60, s % 60) if s >= 60 else "%ds" % s


def line(task, role, m):
    t = m["tokens"]
    extra = " (%d replies unpriced)" % m["unpriced_replies"] if m["unpriced_replies"] else ""
    cost = "no cost" if m["cost_usd"] is None else ("" if m.get("cost_source") == "claude-code" else "~") + money(m["cost_usd"])
    return "%s: %s, %s%s, %d replies, tokens in %d / cache write %d / cache read %d / out %d" % (
        " ".join(x for x in (task, role) if x), duration(m["seconds"]), cost, extra, m["replies"],
        t["input"], t["cache_write"], t["cache_read"], t["output"])


def cmd_summary(a):
    s = summarize(read_rows(usage_path(a.home, a.topic)))
    if a.json:
        print(json.dumps(s, ensure_ascii=False, indent=1, sort_keys=True))
        return
    t = s["total"]
    if not t["runs"]:
        print("no runs recorded")
        return
    print("estimated cost %s over %d runs (list prices checked %s%s; not a bill)%s" % (
        money(t["cost_usd"]), t["runs"], PRICES_CHECKED,
        ", %s looked up on the pricing page" % ", ".join(s["fetched_prices"]) if s["fetched_prices"] else "",
        ", %d replies unpriced" % t["unpriced_replies"] if t["unpriced_replies"] else ""))
    print("agent time %s (parallel runs add up)%s" % (
        duration(t["seconds"]), ", wall clock %s" % duration(s["wall"]["seconds"]) if s["wall"] else ""))
    for role, b in sorted(s["roles"].items(), key=lambda kv: -(kv[1]["cost_usd"] or 0)):
        print("  %s: %d runs, %s, %s" % (role, b["runs"], duration(b["seconds"]), money(b["cost_usd"])))


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    sub = p.add_subparsers(dest="cmd", required=True)
    for name in ("open", "record", "orchestrator", "summary"):
        q = sub.add_parser(name)
        q.add_argument("home")
        q.add_argument("topic")
        q.add_argument("--projects", help=argparse.SUPPRESS)  # tests: a stand-in for ~/.claude/projects
        if name in ("open", "record"):
            q.add_argument("--task", required=True)
            q.add_argument("--role", required=True)
        if name == "open":
            q.add_argument("--session", required=True)
        if name == "record":
            q.add_argument("--work", required=True)
        if name == "orchestrator":
            q.add_argument("--session")
        if name == "summary":
            q.add_argument("--json", action="store_true")
    a = p.parse_args(argv)
    a.home = os.path.abspath(a.home)
    {"open": cmd_open, "record": cmd_record, "orchestrator": cmd_orchestrator, "summary": cmd_summary}[a.cmd](a)


if __name__ == "__main__":
    try:
        main()
    except SystemExit as e:
        if isinstance(e.code, str):
            print(e.code, file=sys.stderr)
            sys.exit(1)
        raise
