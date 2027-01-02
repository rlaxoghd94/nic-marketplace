#!/usr/bin/env python3
"""the-factory dashboard: a local, read-only view of a factory home.

Reads <home>/.the-factory/ (usage.jsonl included: it never opens a transcript; and HEALTH.md, the ledger of
/the-factory:check-health), the rex CLI, and the topic's changes with read-only git commands (`diff`, `rev-parse`,
`merge-base`). Writes no factory file and keeps no copy of a diff. The only side effect is
`rex focus <block>` on POST /api/focus.
"""
import argparse
import json
import os
import re
import subprocess
import sys
import threading
import time
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, unquote, urlparse

HERE = os.path.dirname(os.path.abspath(__file__))
UI_DIR = os.path.join(HERE, "ui")
sys.path.insert(0, os.path.join(HERE, os.pardir, os.pardir, "scripts"))
try:  # the same validator the orchestrator runs before it changes phase; the dashboard only reads its answer
    import check as factory_check
except Exception:  # a copy of the dashboard without the plugin's scripts still serves the page
    factory_check = None
try:  # totals of usage.jsonl, summed the way the report's summary line sums them
    import usage as factory_usage
except Exception:
    factory_usage = None
SKIP_DIRS = {"wiki", "work"}
TOPIC_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*$")
LOG_LIMIT = 50
TIMELINE_LIMIT = 80
TEXT_LIMIT = 4000               # a brief or a root cause longer than this is cut; the file has the rest
RESULT_LINES = 30
DIFF_LIMIT = 400_000            # characters of one file's diff sent to the page; a longer one is cut and says so
FILES_LIMIT = 2000              # changed files listed for one repository
TAIL_LINES = 8                  # lines of a pane's screen shown under its task
PANE_QUIET_S = 10 * 60          # a pane whose screen has not changed for this long is shown as quiet
# The six steps a person follows, and the STATE.md phases that belong to each.
STAGES = (("spec", ("spec", "interview")), ("plan", ("plan",)), ("build", ("build", "simplify")),
          ("verify", ("verify",)), ("report", ("report", "awaiting-human")), ("ship", ("approved", "shipped")))  # `dropped` belongs to no step
TASK_COLS = ("id", "repo", "reqs", "agent", "model/effort", "owns", "after", "parallel", "status", "merged", "work")
TASK_STATUS = {"todo", "running", "done", "blocked", "retired"}
# A task's status in a new-format topic -> the status word the page knows. The new word is given as `state`.
OLD_STATUS = {"waiting": "todo", "ready": "todo", "running": "running", "problem": "running",
              "needs-human": "blocked", "failed": "blocked", "done": "done", "retired": "retired"}
ACTIVE_PHASES = {"plan", "build", "simplify", "verify", "report"}  # phases where the orchestrator should be moving
CONTENT_TYPES = {
    ".html": "text/html; charset=utf-8", ".css": "text/css; charset=utf-8",
    ".js": "text/javascript; charset=utf-8", ".json": "application/json",
    ".svg": "image/svg+xml", ".png": "image/png", ".ico": "image/x-icon",
    ".woff2": "font/woff2",
}


# ---------- pure parsers ----------

def none_if_blank(v):
    """'-', '' and template placeholders '<...>' mean unknown."""
    if v is None:
        return None
    v = v.strip()
    if v in ("", "-") or (v.startswith("<") and v.endswith(">")):
        return None
    return v


def to_int(v):
    v = none_if_blank(v)
    try:
        return int(v) if v is not None else None
    except ValueError:
        return None


def to_float(v):
    v = none_if_blank(v)
    try:
        n = float(v.lstrip("$")) if v is not None else None
        return n if n is not None and n > 0 else None
    except ValueError:
        return None


def parse_kv(text):
    """`key: value` lines at column 0 (first occurrence wins)."""
    out = {}
    for line in text.splitlines():
        m = re.match(r"^([A-Za-z][\w-]*):(?:\s+(.*))?$", line)
        if m and m.group(1) not in out:
            out[m.group(1)] = (m.group(2) or "").strip()
    return out


def split_row(line):
    s = line.strip()
    if s.startswith("|"):
        s = s[1:]
    if s.endswith("|"):
        s = s[:-1]
    return [c.strip() for c in s.split("|")]


def parse_table(lines):
    """First Markdown pipe table in `lines` -> list of dicts keyed by header."""
    rows, header = [], None
    for line in lines:
        if not line.strip().startswith("|"):
            if header is not None:
                break
            continue
        cells = split_row(line)
        if header is None:
            header = [KO.get(c.lower(), c.lower()) for c in cells]
        elif all(re.fullmatch(r":?-{3,}:?", c) for c in cells if c):
            continue
        else:
            cells += [""] * (len(header) - len(cells))
            rows.append(dict(zip(header, cells)))
    return rows


# Headings and labels of the ko templates, under the names the parsers use.
KO = {
    "저장소": "repos", "요약": "summary", "인수 기준": "acceptance criteria", "검증하지 못한 항목": "not verified",
    "위험": "risks", "먼저 보실 곳": "where to look first", "가정과 spec과의 차이": "assumptions and deviations",
    "간결화": "simplification", "결정": "decision", "근거": "evidence", "검토 메모": "review notes",
    "목표": "goal", "범위 밖": "non-goals", "화면 검토": "ui review",
}
HUMAN_CHECKS = ("checks only you", "사람만 할 수 있는 확인")
UI_LOOKS = ("looks", "눈에 띈 점")
SHOT_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*\.png")


def sections(text):
    """`## Heading` -> list of body lines, keyed in English. Text before the first heading is under ''."""
    out, cur = {"": []}, ""
    for line in text.splitlines():
        m = re.match(r"^##\s+(.*?)\s*$", line)
        if m:
            cur = m.group(1).lower()
            cur = KO.get(cur, cur)
            out[cur] = []
        else:
            out[cur].append(line)
    return out


def strip_comments(text):
    return re.sub(r"<!--.*?-->", "", text, flags=re.S)


def bullets(lines, numbered=False):
    pat = r"^\s*\d+[.)]\s+(.*)$" if numbered else r"^\s*[-*]\s+(.*)$"
    return [m.group(1).strip() for m in (re.match(pat, l) for l in lines) if m]


def paragraph(lines):
    text = "\n".join(l for l in lines).strip()
    return text or None


def parse_project(text):
    kv = parse_kv(text)
    repos = [r.get("repo") for r in parse_table(sections(text).get("repos", []))]
    return {
        "mode": none_if_blank(kv.get("mode")), "language": none_if_blank(kv.get("language")),
        "panes_mode": none_if_blank(kv.get("panes")),
        "max_attempts": to_int(kv.get("max-attempts")), "max_fix_rounds": to_int(kv.get("max-fix-rounds")),
        "pane_timeout_minutes": to_int(kv.get("pane-timeout-minutes")),
        "topic_budget_usd": to_float(kv.get("topic-budget-usd")),
        "paths": {r["repo"]: r["path"] for r in parse_table(sections(text).get("repos", []))
                  if none_if_blank(r.get("repo")) and none_if_blank(r.get("path"))},
        "repos": [r for r in (none_if_blank(x) for x in repos) if r],
    }


def parse_panes(value):
    """'block:a=t3-implementer, block:b=v1-verifier' -> [(id, name)]."""
    out = []
    for part in (value or "").split(","):
        part = part.strip()
        if not part or part == "-":
            continue
        pid, _, name = part.partition("=")
        out.append((pid.strip(), name.strip() or None))
    return out


def task_row(r):
    """One row of a Tasks table, by column name -> task dict."""
    model, effort = None, None
    me = none_if_blank(r.get("model/effort"))
    if me:
        a, _, b = me.partition("/")
        model, effort = none_if_blank(a), none_if_blank(b)
    return {
        "id": none_if_blank(r.get("id")), "repo": none_if_blank(r.get("repo")),
        "reqs": none_if_blank(r.get("reqs")), "agent": none_if_blank(r.get("agent")),
        "model": model, "effort": effort, "owns": none_if_blank(r.get("owns")),
        "after": none_if_blank(r.get("after")), "parallel": none_if_blank(r.get("parallel")),
        "status": none_if_blank(r.get("status")), "merged": none_if_blank(r.get("merged")),
        "work": none_if_blank(r.get("work")),
    }


def log_task_rows(text):
    """Task rows the orchestrator moved from STATE.md to LOG.md to keep STATE.md short: table rows with the
    Tasks columns, one per line. A later row for the same ID wins."""
    out = {}
    for line in text.splitlines():
        if not line.lstrip().startswith("|"):
            continue
        cells = split_row(line)
        if len(cells) == len(TASK_COLS) and cells[8].lower() in TASK_STATUS:
            t = task_row(dict(zip(TASK_COLS, cells)))
            if t["id"]:
                out[t["id"]] = t
    return list(out.values())


def norm_time(t):
    """`+0900` -> `+09:00`: browsers read only the second form."""
    return re.sub(r"([+-]\d{2})(\d{2})$", r"\1:\2", t)


def parse_state(text):
    """STATE.md -> (dict, errors). Never raises on bad content."""
    text = strip_comments(text)
    errors = []
    kv = parse_kv(text)
    if "phase" not in kv:
        errors.append("STATE.md has no phase: line")
    for key in ("attempt", "fix-round"):
        if kv.get(key) and to_int(kv[key]) is None and none_if_blank(kv[key]) is not None:
            errors.append(f"STATE.md {key}: is not a number: {kv[key]!r}")
    sec = sections(text)
    repos = [{"repo": none_if_blank(r.get("repo")), "branch": none_if_blank(r.get("branch")),
              "base": none_if_blank(r.get("base")), "approved_tree": none_if_blank(r.get("approved-tree"))}
             for r in parse_table(sec.get("repos", []))]
    tasks = [task_row(r) for r in parse_table(sec.get("tasks", []))]
    if re.search(r"^format:[ \t]*2[ \t]*$", "\n".join(sec[""]), re.M):
        for t in tasks:
            t.update(state=t["status"], status=OLD_STATUS.get(t["status"], t["status"]))
    return {
        "phase": none_if_blank(kv.get("phase")), "scale": none_if_blank(kv.get("scale")),
        "attempt": to_int(kv.get("attempt")), "fix_round": to_int(kv.get("fix-round")),
        "panes": parse_panes(kv.get("panes")), "next": none_if_blank(kv.get("next")),
        "updated": none_if_blank(kv.get("updated")), "repos": repos, "tasks": tasks,
    }, errors


def parse_log(text):
    out = []
    for line in text.splitlines():
        parts = line.strip().split(None, 2)
        if len(parts) >= 2 and not parts[0].startswith(("|", "#", "<")):
            out.append({"time": norm_time(parts[0]), "phase": parts[1], "event": parts[2] if len(parts) > 2 else ""})
    return out


def started_at(task_id, log):
    """Time of the first LOG line whose event names the task id as a word."""
    if not task_id:
        return None
    pat = re.compile(r"(?<![\w-])" + re.escape(task_id) + r"(?![\w])")
    for e in log:
        if pat.search(e["event"]):
            return e["time"]
    return None


def card_events(text):
    """events.jsonl -> ({card id: time of its first `started`}, {card id: the title it was given last, by `created`
    or a later `set`}). A line that cannot be read is skipped."""
    started, titles = {}, {}
    for line in text.split("\n"):
        try:
            e = json.loads(line)
            card, name = e["card"], e["event"]
            if name == "started":
                started.setdefault(card, e["time"])
            elif name == "created" or (name == "set" and e["field"] == "title"):
                titles[card] = e["value" if name == "set" else "title"]
        except (ValueError, KeyError, TypeError):
            continue
    return started, titles


def clip(text, limit=TEXT_LIMIT):
    text = text.strip()
    return text if len(text) <= limit else text[:limit].rstrip() + " …"


def parse_briefs(text, ids):
    """A planner work file -> {task id: brief text}. A brief is the body of a `### <task id>` heading, wherever
    it stands and whatever language the file is in; `### T1 <-> T2` is a contract and is not taken."""
    wanted = {i.lower(): i for i in ids if i}
    out, cur = {}, None
    for line in strip_comments(text).splitlines():
        if re.match(r"^#{2,3}\s", line):
            cur = brief_heading(line, wanted)[0]
            if cur:
                out[cur] = []
        elif cur:
            out[cur].append(line)
    return {k: clip("\n".join(v)) for k, v in out.items() if "\n".join(v).strip()}


def brief_heading(line, wanted):
    """`### T1` or `### T1 <what the task makes, in plain words>` -> (task id, title or None); (None, None) for
    any other heading. `### T1 <-> T2` is a contract."""
    m = re.match(r"^###\s+(\S+?)[:.]?(?:\s+(.*?))?\s*$", line)
    tid = wanted.get(m.group(1).lower()) if m else None
    if not tid or re.match(r"(<-+>?|-+>|↔|⇄|<=>)", m.group(2) or ""):
        return None, None
    return tid, none_if_blank(m.group(2))


def brief_titles(text, ids):
    """A planner work file -> {task id: the one line its brief heading carries after the ID}."""
    wanted = {i.lower(): i for i in ids if i}
    found = (brief_heading(l, wanted) for l in strip_comments(text).splitlines() if l.startswith("###"))
    return {tid: clip(title, 200) for tid, title in found if tid and title}


def brief_goal(text):
    """The `Goal:` line of a brief, or None when it has none."""
    for line in text.splitlines():
        m = re.match(r"^\s*(?:[-*]\s+)?\**(?:goal|목표)\**\s*[:：]\**\s*(.+)$", line, re.I)
        if m:
            return m.group(1).strip()
    return None


def first_line(text):
    return next((l.strip() for l in text.splitlines() if l.strip()), None)


def sentences(text, n=1, limit=200):
    """The first `n` sentences of a paragraph on one line."""
    flat = " ".join(text.split())
    out = " ".join(re.split(r"(?<=[.!?。])\s+", flat)[:n])
    return out if len(out) <= limit else out[:limit].rstrip() + " …"


def parse_spec_intro(text):
    """spec.md -> what the topic makes: its status, the Goal paragraph, one line of it, and the non-goals."""
    sec = sections(strip_comments(text))
    goal = "\n".join(l for l in sec.get("goal", []) if not re.match(r"^\s*<.*>\s*$", l)).strip()
    return {"status": none_if_blank(parse_kv("\n".join(sec.get("", []))).get("status")),
            "goal": clip(goal, 1500) if goal else None, "goal_line": sentences(goal) if goal else None,
            "non_goals": [clip(b, 400) for b in bullets(sec.get("non-goals", []))
                          if none_if_blank(b) and not re.fullmatch(r"(none|없음)\.?", b, re.I)][:30]}


def parse_spec(text):
    """spec.md -> ordered {requirement id: {"title", "acs": {AC id: text}}}. An AC's text stops before its verify method."""
    reqs = {}
    for line in strip_comments(text).splitlines():
        m = re.match(r"^###\s+(R\d+)\b[\s:.\-—]*(.*?)\s*$", line)
        if m:
            reqs.setdefault(m.group(1), {"title": none_if_blank(m.group(2)), "acs": {}})
            continue
        m = re.match(r"^\s*[-*]\s+\**((R\d+)-AC\d+)\**\s*[:：]\s*(.*)$", line)
        if m:
            body = re.split(r"\s+[—–-]+\s+(?:verify|검증)\b", m.group(3), maxsplit=1)[0].strip()
            reqs.setdefault(m.group(2), {"title": None, "acs": {}})["acs"][m.group(1)] = body
    return reqs


def task_requirements(cell, spec):
    """A task's `reqs` cell -> [{"id", "title", "acs": [{"id", "text"}]}], in the order the cell names them.
    `R1` stands for every AC of R1; `R1-AC2` for that one. An ID the spec does not have is kept, without text."""
    out = {}
    for item in re.split(r"[,\s]+", cell or ""):
        m = re.fullmatch(r"(R\d+)(?:-AC\d+)?", item)
        if not m:
            continue
        req = spec.get(m.group(1), {"title": None, "acs": {}})
        entry = out.setdefault(m.group(1), {"id": m.group(1), "title": req["title"], "acs": []})
        acs = list(req["acs"]) if item == m.group(1) else [item]
        for ac in acs:
            if all(a["id"] != ac for a in entry["acs"]):
                entry["acs"].append({"id": ac, "text": req["acs"].get(ac)})
    return list(out.values())


def parse_result(text):
    """A task's work file -> what it reports: STATUS, the per-AC lines and, for a fix task, the root cause."""
    m = re.search(r"^STATUS:\s*(.+?)\s*$", text, re.M)
    sec = sections(strip_comments(text))
    per_ac = [l.strip() for l in sec.get("per ac", []) if l.strip()][:RESULT_LINES]
    cause = paragraph(sec.get("root cause", []))
    if cause and cause.startswith("<") and cause.endswith(">"):
        cause = None
    left = paragraph(sec.get("not done / blocked", []))
    if left and (re.fullmatch(r"[-*\s]*(none|없음)\.?", left, re.I) or (left.startswith("<") and left.endswith(">"))):
        left = None
    return {"status": m.group(1) if m else None, "per_ac": per_ac, "root_cause": clip(cause) if cause else None,
            "not_done": clip(left, 800) if left else None}


def stage_of(phase):
    return next((name for name, phases in STAGES if phase in phases), None)


def task_progress(tasks):
    """How many tasks are in each status; a retired task is no longer part of the plan."""
    live = [t["status"] for t in tasks if t["status"] != "retired"]
    return {"total": len(live), "done": live.count("done"), "running": live.count("running"),
            "blocked": live.count("blocked"), "todo": live.count("todo")}


def order_tasks(tasks):
    """Give each task `deps` (the tasks its `after` cell names) and `level`: 0 when it waits for nothing, else one
    more than the deepest task it waits for. Tasks of one level do not wait for each other."""
    by_id = {t["id"]: t for t in tasks if t["id"]}
    for t in tasks:
        t["deps"] = [d for d in re.split(r"[,\s]+", t["after"] or "") if d in by_id and d != t["id"]]

    def level(t, seen):
        if "level" not in t:
            if t["id"] in seen:  # a cycle in `after`: stop here, the plan gate reports it
                return 0
            t["level"] = 1 + max((level(by_id[d], seen | {t["id"]}) for d in t["deps"]), default=-1)
        return t["level"]
    for t in tasks:
        level(t, frozenset())
    return tasks


def id_pattern(ids):
    ids = sorted((re.escape(i) for i in ids if i), key=len, reverse=True)
    return re.compile(r"(?<![\w-])(" + "|".join(ids) + r")(?![\w])") if ids else None


def fix_notes(log, ids):
    """{fix task id: {"for": the task it repairs or None, "why": one line}} from LOG lines that say
    `fix task <id>`. `fix task <id>: <text>` gives the line; without it, the rest of the event stands in."""
    pat, out = id_pattern(ids), {}
    if not pat:
        return out
    for e in log:
        ev = e["event"]
        for m in re.finditer(r"fix tasks?\s+(\S+?)(?=[\s:：,;.)]|$)(?:\s*[:：]\s*(.+))?", ev, re.I):
            tid = next((i for i in ids if i and i.lower() == m.group(1).lower()), None)
            if not tid or tid in out:
                continue
            head = re.sub(r"[;,\s]*(?:added|adds?|opened|created|->|→|=>)?\s*$", "", ev[:m.start()], flags=re.I)
            head = re.sub(r"^\S+\s+[A-Z]+(?:->\w+)?(?:\s*\([^)]*\))?\s*:\s*", "", head)
            source = next((x for x in pat.findall(ev[:m.start()]) if x != tid), None)
            why = (m.group(2) or head).strip()
            out[tid] = {"for": source, "why": clip(why, 240) if why else None}
    return out


EVENT_KINDS = (
    ("you", re.compile(r"^human\b|\bhuman:|^attempt\s+\d+\s+(approved|rejected)\b|^(approved|rejected)\b", re.I)),
    ("fix", re.compile(r"\bfix tasks?\b|\bfix-round\s+\d", re.I)),
    ("result", re.compile(r"\b\d+\s+(PASS|FAIL|UNVERIFIED|HIGH|MEDIUM|LOW)\b|\bof\s+\d+\s+AC\b")),
    ("issue", re.compile(r"\b(PARTIAL|BLOCKED|SPEC-GAP|INCOMPLETE|FAIL(ED)?|blocked|failed|conflict|timed out)\b")),
    ("report", re.compile(r"attempts/\d+\.md|\breport written\b", re.I)),
)


def timeline(log, ids):
    """LOG lines (oldest first) -> the events a person follows, newest first. A line that decides, fails, repairs
    or reports is one event with its text. Lines that only say a task started, finished or was merged are
    counted together into one `progress` event until the next such line."""
    pat = id_pattern(ids)
    out, run = [], None
    for e in log:
        ev = e["event"]
        tasks = list(dict.fromkeys(pat.findall(ev))) if pat else []
        kind = next((k for k, rx in EVENT_KINDS if rx.search(ev)), None)
        step = None
        if kind is None:
            if re.search(r"\bmerged\b", ev, re.I) and tasks and not re.search(r"\bstarted\b", ev, re.I):
                step = "merged" if not re.search(r"\bdone\b", ev, re.I) else "done"
            elif re.search(r"\bstarted\b", ev, re.I):
                step = "started"
            elif re.search(r"\bdone\b", ev, re.I) and tasks:
                step = "done"
        if step is None:
            run = None
            out.append({"time": e["time"], "phase": e["phase"], "kind": kind or "note", "text": ev, "tasks": tasks})
            continue
        names = tasks or re.findall(r"(?<![\w/.-])[a-z]\d+-[a-z][a-z-]*(?![\w.])", ev)
        if run is None or run["phase"] != e["phase"]:
            run = {"time": e["time"], "phase": e["phase"], "kind": "progress",
                   "started": [], "done": [], "merged": []}
            out.append(run)
        run["end"] = e["time"]
        for n in names:
            if n not in run[step]:
                run[step].append(n)
            if step == "done" and re.search(r"\bmerged\b", ev, re.I) and n not in run["merged"]:
                run["merged"].append(n)
    return [e for e in reversed(out) if e["kind"] != "progress" or e["started"] or e["done"] or e["merged"]]


def risk_counts(risks):
    """Risk lines -> how many of each severity; a line that names none counts as `other`."""
    names = {"high": "high", "높음": "high", "medium": "medium", "중간": "medium", "low": "low", "낮음": "low"}
    out = {"high": 0, "medium": 0, "low": 0, "other": 0}
    for r in risks:
        m = re.match(r"^[\s*`\[]*(high|medium|low|높음|중간|낮음)", r, re.I)
        out[names[m.group(1).lower()] if m else "other"] += 1
    return out


def split_dash(item):
    for sep in (" — ", " – ", " - "):
        if sep in item:
            a, b = item.split(sep, 1)
            return a.strip(), b.strip()
    return item.strip(), None


def parse_ui(lines):
    """The report's UI review section -> the ui-reviewer's checks, its findings and what it noticed.
    `checks` is empty when no ui-reviewer ran."""
    checks = []
    for r in parse_table(lines):
        m = re.match(r"[`*]*(U\d+)\b[`*]*\s*(.*)$", (r.get("check") or "").strip())
        if m:
            checks.append({"id": m.group(1), "name": m.group(2) or None,
                           "verdict": none_if_blank(r.get("verdict")), "evidence": none_if_blank(r.get("evidence"))})
    cut = next((i for i, l in enumerate(lines) if l.strip().lower().startswith(UI_LOOKS)), len(lines))
    return {"checks": checks, "findings": bullets(lines[:cut]), "looks": bullets(lines[cut:])}


def ui_counts(ui):
    verdicts = [(c["verdict"] or "").strip("*`").upper() for c in ui["checks"]]
    return {"ui_total": len(verdicts) or None, "ui_fail": sum(v.startswith("FAIL") for v in verdicts),
            "ui_unverified": sum(v.startswith("UNVERIFIED") for v in verdicts), "ui_looks": len(ui["looks"])}


def shots(tdir):
    """Screenshot file names the ui-reviewer's probe left in work/ui/. They go when the decision is recorded."""
    try:
        return sorted(f for f in os.listdir(os.path.join(tdir, "work", "ui")) if SHOT_NAME.fullmatch(f))
    except OSError:
        return []


def parse_attempt(text):
    """attempts/<N>.md -> report dict."""
    sec = sections(strip_comments(text))
    head = parse_kv("\n".join(sec.get("", [])))
    repos = [{k: none_if_blank(r.get(k)) for k in ("repo", "branch", "base", "head", "tree")}
             for r in parse_table(sec.get("", []))]
    acs = [{"id": none_if_blank(r.get("ac")), "repo": none_if_blank(r.get("repo")),
            "verdict": none_if_blank(r.get("verdict")), "evidence": none_if_blank(r.get("evidence"))}
           for r in parse_table(sec.get("acceptance criteria", []))]
    risk_lines = sec.get("risks", [])
    cut = next((i for i, l in enumerate(risk_lines) if l.strip().lower().startswith(HUMAN_CHECKS)),
               len(risk_lines))
    decision = parse_kv("\n".join(sec.get("decision", [])))
    fb_lines, in_fb = [], False
    for line in sec.get("decision", []):
        if re.match(r"^feedback:", line):
            in_fb = True
            fb_lines.append(line.split(":", 1)[1].strip())
        elif in_fb and re.match(r"^[A-Za-z][\w-]*:", line):
            in_fb = False
        elif in_fb:
            fb_lines.append(line)
    look = []
    for item in bullets(sec.get("where to look first", []), numbered=True):
        loc, why = split_dash(item)
        look.append({"location": loc.strip("`"), "why": why})
    return {
        "scale": none_if_blank(head.get("scale")), "repos": repos,
        "summary": paragraph(sec.get("summary", [])), "acs": acs,
        "not_verified": bullets(sec.get("not verified", [])),
        "risks": bullets(risk_lines[:cut]), "human_checks": bullets(risk_lines[cut:]),
        "look_first": look, "assumptions": bullets(sec.get("assumptions and deviations", [])),
        "review_notes": bullets(sec.get("review notes", [])), "ui": parse_ui(sec.get("ui review", [])), "change": none_if_blank(head.get("change")),
        "simplification": paragraph(sec.get("simplification", [])),
        "decision": none_if_blank(decision.get("decision")),
        "approved_trees": none_if_blank(decision.get("approved-trees")),
        "feedback": none_if_blank("\n".join(fb_lines)),
    }


def ac_counts(acs):
    total = len(acs)
    verdicts = [(a["verdict"] or "").upper() for a in acs]
    p, f = verdicts.count("PASS"), verdicts.count("FAIL")
    return {"ac_total": total, "ac_pass": p, "ac_fail": f, "ac_unverified": total - p - f}


PERMISSION_PATTERNS = [
    re.compile(r"Do you want to (proceed|make this edit|create|allow|run|fetch|use)", re.I),
    re.compile(r"❯\s*1\.\s*Yes"),
    re.compile(r"Enter to select.*(Esc|navigate)", re.I),
    re.compile(r"Esc to cancel", re.I),
    re.compile(r"\(y/n\)\s*$", re.I),
]


# What is on a pane's screen but says nothing about the work: box borders, the empty input line, the status bar
# and the spinner Claude Code draws while it thinks.
CHROME = re.compile(r"^[\s│╭╮╰╯─━┄┈|+=_·•-]*$|^[\s│]*[❯>]\s*$|esc to interrupt|\? for shortcuts|shift\+tab|"
                    r"bypass permissions|auto-accept|tokens?\)?\s*$|^\s*(Tip|Context left)\b", re.I)


def unbox(line):
    """A screen line without the box Claude Code draws around a prompt."""
    return re.sub(r"^\s*[│|]\s?|\s*[│|]\s*$", "", line).rstrip()


def activity_line(lines):
    """The newest line of a screen that says what the agent is doing, or None. The newest tool call wins:
    `⏺ Bash(pnpm test)` reads as `Bash(pnpm test)`. Without one, the last line that is not a border, the input
    line, the status bar, a tool's output or a menu option."""
    for line in reversed(lines[-40:]):
        m = re.match(r"^\s*[⏺●]\s*(\S.*)$", unbox(line))
        if m:
            return m.group(1).strip()[:160]
    for line in reversed(lines):
        text = unbox(line).strip()
        if not text or CHROME.search(text) or re.match(r"^(⎿|[❯>]?\s*\d+\.\s|Enter to select)", text):
            continue
        return re.sub(r"^[✻✽✢∙*]\s*", "", text).strip()[:160] or None
    return None


def screen_tail(lines, n=TAIL_LINES):
    """The last `n` lines of a screen that carry text, without their box."""
    kept = [unbox(l) for l in lines if unbox(l).strip() and not re.fullmatch(r"[\s│╭╮╰╯─━|+=_-]*", l)]
    return [l[:200] for l in kept[-n:]]


def classify_capture(text):
    """Pane capture -> (state, prompt line or None, last non-empty line or None)."""
    lines = [l.rstrip() for l in (text or "").splitlines() if l.strip()]
    last = lines[-1].strip()[:160] if lines else None
    tail = lines[-25:]
    if any(p.search(l) for l in tail for p in PERMISSION_PATTERNS):
        ask = next((l.strip() for l in reversed(tail)
                    if re.search(r"Do you want|\?\s*$", l) and not l.strip().startswith(("❯", "│ ❯"))), None)
        return "permission", (ask.strip("│ ").strip()[:160] if ask else last), last
    return "working", None, last


# ---------- the health ledger, HEALTH.md ----------
# The format is the one scripts/health.py writes, in English or Korean, and the tables 1.6.0 wrote. As there, a line
# that does not fit is an error, not a line to skip; it costs the view that repository only.

HEALTH_HEADINGS = {
    "Open items": "open", "열린 항목": "open", "Ignored items": "ignored", "무시한 항목": "ignored",
    "Not read yet": "unread", "아직 못 읽은 범위": "unread", "Item details": "details", "항목 상세": "details",
}
HEALTH_TITLES = {
    "ID": "id", "Severity": "sev", "심각도": "sev", "Title": "title", "제목": "title", "Location": "location",
    "위치": "location", "Kind": "kind", "종류": "kind", "Found by": "source", "찾은 방법": "source",
    "First seen": "since", "처음 발견": "since", "Checks open": "checks", "열린 점검 수": "checks",
    "When it goes wrong": "scenario", "문제가 되는 상황": "scenario", "Reason": "reason", "이유": "reason",
}
HEALTH_COLUMNS = {  # the second of each is that of 1.6.0
    "open": (["id", "sev", "title", "location", "kind", "source", "since", "checks"],
             ["id", "sev", "location", "kind", "scenario", "since"]),
    "ignored": (["id", "location", "kind", "source", "reason"], ["id", "location", "kind", "reason"]),
}
HEALTH_CELLS = {  # what a cell must look like, for the columns that take no free text
    "id": r"H[0-9]+", "sev": r"P[012]", "location": r"`(.+)` (.+)", "checks": r"[1-9][0-9]{0,8}",
    "kind": r"bug|error-handling|security|test-gap|maintenance", "source": r"review|lint|cycle|complexity",
}
HEALTH_HEADER = (r"Last check: (.*?), commit (.*?), agent cost (.*?), next ID H[0-9]+",
                 r"마지막 점검: (.*?), 커밋 (.*?), 에이전트 비용 (.*?), 다음 ID H[0-9]+")
HEALTH_COVERAGE = (r"Coverage: (everything read|no files to review|[1-9][0-9]* files? not read)",
                   r"검토 상태: (전체를 읽음|검토할 파일이 없음|못 읽은 파일 [1-9][0-9]*개)")
# How the script words the size of a long function: the note of its place, and the end of its title.
HEALTH_LINES = (r"lines ([0-9]{1,9})-([0-9]{1,9})", r"([0-9]{1,9})-([0-9]{1,9})줄")
HEALTH_BRANCHES = (r".* with ([0-9]{1,9}) branch(?:es)?", r".*분기가 ([0-9]{1,9})개임")
HEALTH_PARTS = (  # of a detail block, in their order
    ("problem", (r"(?:Problem|문제): (\S.*)",)),
    ("fix", (r"(?:Fix|고칠 방향): (\S.*)",)),
    ("evidence", (r"(?:Evidence|근거):", r"Evidence: ([0-9]{1,9}) places, first ([0-9]{1,9}):",
                  r"근거: ([0-9]{1,9})곳 중 ([0-9]{1,9})곳:")),
    ("rerun", (r"(?:Rerun|다시 뽑기): `(.+)`",)),
)


class UnreadableLine(Exception):
    """A line of HEALTH.md that breaks the format; `number` counts from 1."""

    def __init__(self, number):
        super().__init__(number)
        self.number = number


def match_any(patterns, line):
    return next(filter(None, (re.fullmatch(p, line) for p in patterns)), None)


def health_cells(line):
    """The cells of a table row, `\\|` being a pipe inside one; None for the rule under the titles."""
    cells = re.split(r"(?<!\\)\|", line.strip()[1:])
    if len(cells) > 1 and not cells[-1]:
        cells.pop()
    cells = [c.strip().replace("\\|", "|") for c in cells]
    return None if all(re.fullmatch(r":?-{3,}:?", c) for c in cells) else cells


def health_item(columns, cells):
    """One table row -> item without its details, or None when the row is wrong."""
    if len(cells) != len(columns):
        return None
    row = dict(zip(columns, cells))
    if not all(re.fullmatch(HEALTH_CELLS[k], v) for k, v in row.items() if k in HEALTH_CELLS):
        return None
    path, function = re.fullmatch(HEALTH_CELLS["location"], row["location"]).groups()
    scenario = row.get("scenario", "")
    return {"id": row["id"], "sev": row.get("sev"), "title": row.get("title", scenario), "path": path,
            "function": function, "kind": row["kind"], "source": row.get("source", "review"),
            "since": row.get("since"), "checks": int(row.get("checks", 1)), "problem": scenario, "fix": "",
            "rerun": "", "span": None, "evidence_total": 0, "evidence": []}


def health_span(item):
    """Where a long function starts and ends and how many branches it has (None when the title does not say); None for
    any other item."""
    if item["source"] != "complexity" or len(item["evidence"]) != 1:
        return None
    lines = match_any(HEALTH_LINES, item["evidence"][0]["note"])
    branches = match_any(HEALTH_BRANCHES, item["title"])
    return lines and {"start": int(lines[1]), "end": int(lines[2]), "branches": int(branches[1]) if branches else None}


def health_details(item, start, lines):
    """Fill `item` from the (number, line) pairs under its `#### <ID>`, the heading being line `start`."""
    evidence, part, total, listed, counted = [], -1, None, None, start
    for number, line in lines:
        if part >= 0 and HEALTH_PARTS[part][0] == "evidence":
            place = re.fullmatch(r"- `(.+):([1-9][0-9]{0,8})` `([^`]*)`", line)
            note = re.fullmatch(r"  - (\S.*)", line)
            if place:
                evidence.append({"path": place[1], "line": int(place[2]), "code": place[3], "note": ""})
                continue
            if note and evidence and not evidence[-1]["note"]:
                evidence[-1]["note"] = note[1]
                continue
        for part in range(part + 1, len(HEALTH_PARTS)):
            key, patterns = HEALTH_PARTS[part]
            m = match_any(patterns, line)
            if m:
                break
        else:
            raise UnreadableLine(number)
        if key != "evidence":
            item[key] = m[1]
        elif m.lastindex:
            total, listed, counted = int(m[1]), int(m[2]), number
            if total <= listed:
                raise UnreadableLine(number)
    if listed not in (None, len(evidence)):
        raise UnreadableLine(counted)
    item.update(evidence=evidence, evidence_total=len(evidence) if total is None else total)
    item["span"] = health_span(item)


def health_section(name):
    return {"name": name, "checked": None, "commit": "", "cost": "", "coverage": "", "items": [], "ignored": 0,
            "error": None}


def parse_health_section(name, lines):
    """The (number, line) pairs under `## <name>` -> section. Raises UnreadableLine."""
    out, items, blocks = health_section(name), {}, {}
    header, part, columns, block = False, None, None, None
    for number, line in lines:
        line = line.rstrip()
        if not line:
            continue
        ok = True
        if not header:
            m = match_any(HEALTH_HEADER, line)
            ok = header = bool(m)
            if m:
                date, out["commit"], out["cost"] = ("" if v == "-" else v for v in m.groups())
                out["checked"] = date or None
        elif line.startswith("### ") and line[4:] in HEALTH_HEADINGS:
            part, columns, block = HEALTH_HEADINGS[line[4:]], None, None
        elif part is None:
            m = match_any(HEALTH_COVERAGE, line)
            ok = bool(m) and not out["coverage"]
            if ok:
                out["coverage"] = m[1]
        elif part == "unread":  # 1.6.0 only; nothing shows it
            ok = line.startswith("- ")
        elif part == "details":
            if line.startswith("#### "):
                ok = line[5:] not in blocks
                block = blocks[line[5:]] = (number, [])
            elif block:
                block[1].append((number, line))
            else:
                ok = False
        elif line.lstrip().startswith("|"):
            cells = health_cells(line)
            if cells is None:
                continue
            if columns is None:
                columns = [HEALTH_TITLES.get(c) for c in cells]
                ok = columns in HEALTH_COLUMNS[part]
            else:
                item = health_item(columns, cells)
                ok = bool(item) and not (part == "open" and item["id"] in items)
                if ok and part == "open":
                    items[item["id"]] = item
                elif ok:
                    out["ignored"] += 1
        else:
            ok = False
        if not ok:
            raise UnreadableLine(number)
    for ident, (number, body) in blocks.items():
        if ident not in items:
            raise UnreadableLine(number)
        health_details(items[ident], number, body)
    out["items"] = list(items.values())
    return out


def is_health_section(lines):
    """Whether health.py wrote the section: it has the script's first line or one of its headings."""
    texts = [line.rstrip() for _, line in lines if line.strip()]
    return bool(texts) and (match_any(HEALTH_HEADER, texts[0]) is not None
                            or any(t.startswith("### ") and t[4:] in HEALTH_HEADINGS for t in texts))


def parse_health(text, repos=()):
    """HEALTH.md -> one dict per `## <repository>`, in the file's order. Text above the first is not read, nor is a
    second section of the same name: health.py uses the first. A section that health.py did not write, such as a
    person's notes, is left out unless it is named like one of `repos`. One with a line that cannot be read has no
    items and names the line in `error`."""
    found, name = {}, None
    for number, line in enumerate(text.splitlines(), 1):
        if line.startswith("## "):
            name = line[3:].strip()
            body = []
            found.setdefault(name, body)
        elif name is not None:
            body.append((number, line))
    out = []
    for name, lines in found.items():
        if name not in repos and not is_health_section(lines):
            continue
        try:
            out.append(parse_health_section(name, lines))
        except UnreadableLine as e:
            out.append(dict(health_section(name), error=f"HEALTH.md:{e.number}: cannot read this line"))
    return out


# ---------- rex ----------

def run_cmd(args, timeout=5):
    p = subprocess.run(args, capture_output=True, text=True, timeout=timeout)
    return p.returncode, p.stdout


class Rex:
    """rex CLI access with short caches. `runner(args) -> (rc, stdout)` is injectable."""

    def __init__(self, runner=run_cmd, ttl=3.0):
        self.runner, self.ttl = runner, ttl
        self.lock = threading.Lock()
        self.cache = {}
        self.seen = {}  # block id -> (capture text, wall time it was first seen unchanged)
        self.asked = {}  # block id -> (the question on its screen, wall time it was first seen)

    def _call(self, args):
        try:
            rc, out = self.runner(args)
            return out if rc == 0 else None
        except Exception:
            return None

    def _cached(self, key, fn, fresh=False):
        now = time.monotonic()
        with self.lock:
            hit = self.cache.get(key)
            if hit and not fresh and now - hit[0] < self.ttl:
                return hit[1]
        val = fn()
        with self.lock:
            self.cache[key] = (now, val)
        return val

    def blocks(self, fresh=False):
        """[{'id','label'}] or None when rex is unavailable."""
        def load():
            # `rex block ls --json` needs one session, so list sessions first.
            try:
                sessions = [s["session_id"] for s in json.loads(self._call(["rex", "ls", "--json"]))["sessions"]]
                blocks = []
                for sid in sessions:
                    out = self._call(["rex", "block", "ls", "-s", sid, "--json"])
                    if out is not None:
                        blocks += [{"id": b["block_id"], "label": b.get("label")}
                                   for b in json.loads(out).get("blocks", [])]
                return blocks
            except (ValueError, KeyError, TypeError, AttributeError):
                return None
        return self._cached("blocks", load, fresh)

    def capture(self, block_id):
        return self._cached("cap:" + block_id,
                            lambda: self._call(["rex", "capture", "-b", block_id, "--trim", "--unwrap"]))

    def unchanged_since(self, block_id, text, now=None):
        """Wall time since which this pane's capture has read `text`. Counts only while the server watches."""
        now = time.time() if now is None else now
        with self.lock:
            last = self.seen.get(block_id)
            if not last or last[0] != text:
                self.seen[block_id] = last = (text, now)
            return last[1]

    def asking_since(self, block_id, prompt, now=None):
        """Wall time since which this pane has shown `prompt`. Counts only while the server watches."""
        now = time.time() if now is None else now
        with self.lock:
            last = self.asked.get(block_id)
            if not last or last[0] != prompt:
                self.asked[block_id] = last = (prompt, now)
            return last[1]

    def focus(self, block_id):
        return self._call(["rex", "focus", block_id]) is not None


# ---------- state assembly ----------

def iso_or_none(v):
    return v if isinstance(v, str) and v else None


def iso(ts):
    return datetime.fromtimestamp(ts, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def now_iso():
    return iso(time.time())


def last_activity(tdir):
    """Newest modification time among the files a running topic writes: STATE.md, LOG.md, events.jsonl and work/."""
    paths = [os.path.join(tdir, n) for n in ("STATE.md", "LOG.md", "events.jsonl")]
    try:
        paths += [e.path for e in os.scandir(os.path.join(tdir, "work")) if e.is_file()]
    except OSError:
        pass
    times = []
    for p in paths:
        try:
            times.append(os.stat(p).st_mtime)
        except OSError:
            pass
    return max(times) if times else None


def read(path):
    with open(path, encoding="utf-8", errors="replace") as f:
        return f.read()


def topic_names(factory):
    try:
        names = sorted(os.listdir(factory))
    except OSError:
        return []
    return [n for n in names if n not in SKIP_DIRS and TOPIC_RE.match(n)
            and os.path.isfile(os.path.join(factory, n, "STATE.md"))]


def attempt_files(tdir):
    adir = os.path.join(tdir, "attempts")
    try:
        names = os.listdir(adir)
    except OSError:
        return []
    nums = sorted((int(m.group(1)) for m in (re.fullmatch(r"(\d+)\.md", n) for n in names) if m), reverse=True)
    return [(n, os.path.join(adir, f"{n}.md")) for n in nums]


def resolve_pane(pid, name, blocks):
    """Match a STATE.md pane against rex blocks (full id, or a short-id suffix)."""
    if blocks is None:
        return {"id": pid, "name": name, "state": "unknown"}, None
    for b in blocks:
        if b["id"] == pid or (len(pid) >= 4 and b["id"].endswith(pid)):
            return {"id": b["id"], "name": name, "state": "working"}, b["id"]
    return {"id": pid, "name": name, "state": "gone"}, None


def work_file(tdir, rel):
    """Text of a file under <topic>/work/, or None. `rel` comes from STATE.md, so a path that leaves work/ is not read."""
    if not rel:
        return None
    work = os.path.realpath(os.path.join(tdir, "work"))
    path = os.path.realpath(os.path.join(tdir, rel))
    if os.path.commonpath([work, path]) != work or not os.path.isfile(path):
        return None
    try:
        return read(path)
    except OSError:
        return None


def planner_briefs(tdir, ids):
    """Briefs from every planner work file of the topic; a newer file wins for an ID both have."""
    try:
        files = sorted((e.path for e in os.scandir(os.path.join(tdir, "work"))
                        if e.name.endswith("-planner.md") and e.is_file()), key=os.path.getmtime)
    except OSError:
        return {}, {}
    out, titles = {}, {}
    for path in files:
        try:
            text = read(path)
        except OSError:
            continue
        out.update(parse_briefs(text, ids))
        titles.update(brief_titles(text, ids))
    return out, titles


def describe_tasks(tdir, tasks, log=()):
    """Say what each task is, from what the run already wrote: the planner's brief, else the brief file a pane
    agent was started with, and the spec's text for the requirements the task covers. Reads only."""
    try:
        spec = parse_spec(read(os.path.join(tdir, "spec.md")))
    except OSError:
        spec = {}
    ids = [t["id"] for t in tasks]
    (briefs, titles), fixes = planner_briefs(tdir, ids), fix_notes(log, ids)
    if any("state" in t for t in tasks):  # new format: the card's own title wins
        given = card_events(read_or_empty(os.path.join(tdir, "events.jsonl")))[1]
        titles.update((k, v) for k, v in given.items() if v)
    for t in tasks:
        tid, own = t["id"], f"work/{t['id']}-{t['agent']}" if t["id"] and t["agent"] else None
        brief, source = briefs.get(tid), "planner"
        if not brief and own:
            text = work_file(tdir, own + ".brief.md")
            brief, source = (clip(text), "brief file") if text and text.strip() else (None, None)
        reqs = task_requirements(t["reqs"], spec)
        req_titles = "; ".join(f"{r['id']} {r['title']}" for r in reqs if r["title"])
        summary = brief_goal(brief) if brief else None
        if not summary and brief and source == "planner":
            summary = first_line(brief)
        result = work_file(tdir, t["work"] or (own + ".md" if own else None)) if t["status"] != "todo" else None
        fix = fixes.get(tid) or {}
        # The line a person reads first: what the planner called the task, else what its brief says it is for,
        # else why the orchestrator opened it as a fix. Requirement titles are the last resort.
        t.update(title=titles.get(tid) or summary or fix.get("why") or None,
                 is_fix=tid in fixes, fix_for=fix.get("for"),
                 summary=summary or req_titles or None, brief=brief, brief_source=source if brief else None,
                 requirements=reqs, result=parse_result(result) if result else None)
    return tasks


def topic_usage(tdir, tasks):
    """Time and estimated cost from usage.jsonl, which the orchestrator writes through scripts/usage.py after every
    agent run. Totals per topic, task, role and model; each task row gets its own. None when nothing is recorded."""
    if factory_usage is None:
        return None
    rows = factory_usage.read_rows(os.path.join(tdir, "usage.jsonl"))
    if not rows:
        return None
    s = factory_usage.summarize(rows)
    for t in tasks:
        t["usage"] = s["tasks"].get(t["id"])
    s["sources"] = sorted({r.get("cost_source") or "estimate" for r in rows if r.get("kind") == "run"})
    return s


def run_lanes(tdir, log):
    """When each agent ran and when the topic waited on the human, for one time axis: `runs` from usage.jsonl
    (task, role, start, end) and `waits` from LOG.md, from a report being written to the decision on it. None
    when no run is recorded."""
    if factory_usage is None:
        return None
    runs = [{"task": r.get("task") or "-", "role": r.get("role") or "-", "start": r["start"], "end": r["end"]}
            for r in factory_usage.read_rows(os.path.join(tdir, "usage.jsonl"))
            if r.get("kind") == "run" and r.get("start") and r.get("end")]
    if not runs:
        return None
    waits, asked = [], None
    for e in log:
        if re.search(r"attempts/\d+\.md|\breport written\b", e["event"], re.I):
            asked = e["time"]
        elif asked and EVENT_KINDS[0][1].search(e["event"]):
            waits.append({"start": asked, "end": e["time"]})
            asked = None
    if asked:
        waits.append({"start": asked, "end": None})
    return {"runs": sorted(runs, key=lambda r: r["start"]), "waits": waits}


def verify_progress(tdir):
    """How far the newest verifier work file has got, or None when there is none or it cannot be read."""
    if factory_check is None:
        return None
    try:
        files = [e.path for e in os.scandir(os.path.join(tdir, "work")) if e.name.endswith("-verifier.md")]
        path = max(files, key=os.path.getmtime)
        text = read(path)
        rows = factory_check.ac_rows(text) or []
        verdicts = [factory_check.verdict_of(r[2]) for r in rows]
        waiting = sum(1 for r in rows if "not reached" in r[2].lower())
        return {"status": factory_check.status_of(text), "total": len(rows),
                "pass": verdicts.count("PASS"), "fail": verdicts.count("FAIL"),
                "unverified": verdicts.count("UNVERIFIED") - waiting, "not_reached": waiting,
                "updated": iso(os.path.getmtime(path))}
    except (OSError, ValueError):
        return None


class ReportCheck:
    """The `report` gate of scripts/check.py, cached: it runs git, and the state is rebuilt every few seconds."""

    def __init__(self, ttl=10.0):
        self.ttl, self.lock, self.cache = ttl, threading.Lock(), {}

    def __call__(self, home, name):
        if factory_check is None:
            return None
        now = time.monotonic()
        with self.lock:
            hit = self.cache.get((home, name))
            if hit and now - hit[0] < self.ttl:
                return hit[1]
        try:
            found = factory_check.problems(home, name, "report")
        except Exception as e:
            found = [f"check.py could not run: {e}"]
        result = {"gate": "report", "ok": not found, "problems": found[:12]}
        with self.lock:
            self.cache[(home, name)] = (now, result)
        return result


report_check = ReportCheck()


def build_topic(factory, name, project, blocks, rex, now=None):
    now = time.time() if now is None else now
    tdir = os.path.join(factory, name)
    errors = []
    try:
        st, errs = parse_state(read(os.path.join(tdir, "STATE.md")))
        errors += errs
    except OSError as e:
        st, _ = parse_state("")
        errors.append(f"STATE.md unreadable: {e}")
    log, moved = [], []
    try:
        log_text = read(os.path.join(tdir, "LOG.md"))
        log = parse_log(log_text)
        here = {t["id"] for t in st["tasks"]}
        moved = [t for t in log_task_rows(log_text) if t["id"] not in here]
    except OSError:
        pass
    panes = []
    for pid, pname in st["panes"]:
        pane, live = resolve_pane(pid, pname, blocks)
        pane["last_line"] = None
        if live:
            text = rex.capture(live) or ""
            state, ask, last = classify_capture(text)
            lines = [l.rstrip() for l in text.splitlines() if l.strip()]
            pane.update(state=state, last_line=last, activity=activity_line(lines), tail=screen_tail(lines))
            if state == "permission":
                pane["activity"] = ask or pane["activity"]
                pane["asked_since"] = iso(rex.asking_since(live, ask or last, now))
            if state == "working":
                since = rex.unchanged_since(live, text, now)
                if now - since >= PANE_QUIET_S:
                    pane.update(state="quiet", quiet_since=iso(since))
            if ask:
                pane["prompt"] = ask
        panes.append(pane)
    tasks = []
    starts = {}
    if any("state" in t for t in st["tasks"]):
        starts = card_events(read_or_empty(os.path.join(tdir, "events.jsonl")))[0]
    for t in moved + st["tasks"]:
        # LOG.md is the fallback: a topic that was converted has no `started` event for what ran before that.
        t = dict(t, started_at=starts.get(t["id"]) or started_at(t["id"], log), pane=None)
        for p in panes:
            if t["id"] and p["name"] and (p["name"] == t["id"] or p["name"].startswith(t["id"] + "-")):
                t["pane"] = {k: p.get(k) for k in ("id", "name", "state", "activity", "tail", "prompt",
                                                    "asked_since", "quiet_since")}
        tasks.append(t)
    describe_tasks(tdir, tasks, log)
    order_tasks(tasks)
    try:
        spec_text = read(os.path.join(tdir, "spec.md"))
    except OSError:
        spec_text = ""
    intro = parse_spec_intro(spec_text)
    requirements = [{"id": rid, "title": r["title"], "acs": len(r["acs"])} for rid, r in parse_spec(spec_text).items()]
    attempts = []
    for n, path in attempt_files(tdir):
        try:
            rep = parse_attempt(read(path))
            mtime = datetime.fromtimestamp(os.path.getmtime(path), timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        except (OSError, ValueError) as e:
            errors.append(f"attempts/{n}.md unreadable: {e}")
            continue
        attempts.append(dict({"n": n, "decision": rep["decision"], "feedback": rep["feedback"],
                              "change": rep["change"],
                              "summary": rep["summary"], "mtime": mtime, "risks": risk_counts(rep["risks"]),
                              "look_first": rep["look_first"][:5], "human_checks": len(rep["human_checks"]),
                              "not_verified": [x for x in rep["not_verified"]
                                               if not re.fullmatch(r"(none|없음)\.?", x.strip(), re.I)][:10]},
                             **ac_counts(rep["acs"]), **ui_counts(rep["ui"])))
    topic = {
        "name": name, "phase": st["phase"], "scale": st["scale"],
        "attempt": st["attempt"], "max_attempts": project.get("max_attempts"),
        "budget_usd": project.get("topic_budget_usd"),
        "fix_round": st["fix_round"], "max_fix_rounds": project.get("max_fix_rounds"),
        "next": st["next"], "updated": st["updated"], "repos": st["repos"], "tasks": tasks,
        "panes": panes, "attempts": attempts, "log": list(reversed(log))[:LOG_LIMIT],
        "goal": intro["goal"], "goal_line": intro["goal_line"], "non_goals": intro["non_goals"],
        "spec_status": intro["status"], "requirements": requirements,
        "stage": stage_of(st["phase"]), "progress": task_progress(tasks),
        "timeline": timeline(log, [t["id"] for t in tasks])[:TIMELINE_LIMIT],
    }
    used = topic_usage(tdir, tasks)
    if used:
        topic["usage"] = used
    written = [e["time"] for e in log if re.search(r"attempts/\d+\.md|\breport written\b", e["event"], re.I)]
    if written:
        topic["report_at"] = written[-1]
    lanes = run_lanes(tdir, log)
    if lanes:
        topic["lanes"] = lanes
    if st["phase"] == "verify":
        progress = verify_progress(tdir)
        if progress:
            topic["verify"] = progress
    if st["phase"] == "awaiting-human":  # the moment a human is asked to trust the report
        checked = report_check(os.path.dirname(factory), name)
        if checked:
            topic["check"] = checked
    # Stalled: the phase says the orchestrator is working, yet nothing it writes has changed for longer than a
    # pane is allowed to run, and no pane is producing output. Usually its session ended; /the-factory:run resumes.
    active = last_activity(tdir)
    limit = (project.get("pane_timeout_minutes") or 30) * 60
    if (st["phase"] in ACTIVE_PHASES and active is not None and now - active >= limit
            and not any(p["state"] == "working" for p in panes)):
        topic["stalled_since"] = iso(active)
    if errors:
        topic["errors"] = errors
    return topic


# ---------- what a topic changed: read from git every time, never stored ----------

def git(path, *args, timeout=15):
    """stdout of a read-only git command in the repository at `path`, or None when it fails."""
    try:
        out = subprocess.run(["git", "-C", path, "--no-pager", "-c", "core.quotepath=off", *args],
                             capture_output=True, text=True, errors="replace", timeout=timeout)
    except (OSError, subprocess.SubprocessError):
        return None
    return out.stdout if out.returncode == 0 else None


def is_rev(v):
    """A commit, tree or branch name that is safe to hand to git: no option, no range, no path."""
    return bool(v) and re.fullmatch(r"[A-Za-z0-9][\w./-]{0,200}", v) is not None and ".." not in v


def numstat(text):
    """`git diff --numstat` -> [{"path", "added", "deleted"}]; a binary file has None for both counts. A renamed
    file is listed under its new path."""
    out = []
    for line in (text or "").splitlines():
        parts = line.split("\t")
        if len(parts) != 3:
            continue
        path = re.sub(r"\{[^{}]* => ([^{}]*)\}", r"\1", parts[2]).replace("//", "/")
        path = path.split(" => ")[-1]
        out.append({"path": path, "added": int(parts[0]) if parts[0].isdigit() else None,
                    "deleted": int(parts[1]) if parts[1].isdigit() else None})
    return out


def owner_of(path, repo, tasks):
    """The task whose `owns` matches a changed file, by check.py's own matcher. Fix tasks win over the task they
    repair, because they come later in the table. None when no task owns it or the matcher is not there."""
    if factory_check is None:
        return None
    hit = None
    for t in tasks:
        if t.get("repo") == repo and t.get("status") != "retired" and \
                factory_check.owned(path, factory_check.items(t.get("owns") or "")):
            hit = t["id"]
    return hit


def look_lines(look, repo_name, files):
    """Where the report says to look first -> {path in the repository: "line N" or True}. A location may carry the
    repository's name in front of the path, or not."""
    out = {}
    known = {f["path"] for f in files}
    for item in look or []:
        m = re.match(r"^`?([^\s:`]+?)(?::(\d+))?`?(?:\s|$)", item.get("location") or "")
        if not m:
            continue
        loc = m.group(1)
        path = next((p for p in (loc, loc[len(repo_name) + 1:] if loc.startswith(repo_name + "/") else None)
                     if p in known), None)
        if path:
            out[path] = int(m.group(2)) if m.group(2) else True
    return out


def topic_ranges(home, factory, name, n=None):
    """The commits to compare, per repository: [{"repo", "path", "base", "head", "branch"}]. With `n`, the ones
    attempt n's report names; without, each topic branch as it stands now. A second value lists what could not
    be resolved."""
    tdir = os.path.join(factory, name)
    try:
        project = parse_project(read(os.path.join(factory, "PROJECT.md")))
    except OSError:
        project = parse_project("")
    st, _ = parse_state(read(os.path.join(tdir, "STATE.md")))
    rows = st["repos"]
    if n is not None:
        rows = parse_attempt(read(os.path.join(tdir, "attempts", f"{n}.md")))["repos"]
    out, problems = [], []
    for r in rows:
        repo, rel = r.get("repo"), project["paths"].get(r.get("repo"))
        if not repo or not rel:
            problems.append(f"{repo or 'a repository'} has no path in PROJECT.md")
            continue
        path = os.path.realpath(os.path.join(home, rel))
        base = r.get("base")
        head = r.get("head") if n is not None else ("refs/heads/" + r["branch"] if r.get("branch") else None)
        if not (is_rev(base) and is_rev(head)):
            problems.append(f"{repo} has no base or head to compare")
            continue
        if not (git(path, "rev-parse", "--verify", "--quiet", head + "^{commit}") or "").strip() or \
                not (git(path, "rev-parse", "--verify", "--quiet", base + "^{commit}") or "").strip():
            problems.append(f"{repo}: git does not know {base} or {head.replace('refs/heads/', '')} at {rel}")
            continue
        sha = (git(path, "rev-parse", "--verify", "--quiet", head + "^{commit}") or "").strip()
        out.append({"repo": repo, "path": path, "base": base, "head": head, "branch": r.get("branch"), "sha": sha})
    return out, problems, st


def topic_changes(home, factory, name, n=None):
    """What a topic changed, as files: per repository the range and every changed file with its line counts, the
    task that owns it and whether the report says to look there first. Diffs are not included; `file_diff` reads
    one when it is asked for."""
    ranges, problems, st = topic_ranges(home, factory, name, n)
    tdir = os.path.join(factory, name)
    look = []
    if n is not None:
        look = parse_attempt(read(os.path.join(tdir, "attempts", f"{n}.md")))["look_first"]
    tasks = [t for t in log_task_rows(read_or_empty(os.path.join(tdir, "LOG.md"))) if t["id"] not in
             {x["id"] for x in st["tasks"]}] + st["tasks"]
    describe_tasks(tdir, tasks, parse_log(read_or_empty(os.path.join(tdir, "LOG.md"))))
    repos = []
    for r in ranges:
        # Three dots: what the branch added since it left its base, not what the base did meanwhile.
        text = git(r["path"], "diff", "--numstat", "-M", f"{r['base']}...{r['head']}")
        if text is None:
            problems.append(f"{r['repo']}: git diff failed")
            continue
        files = numstat(text)
        marks = look_lines(look, r["repo"], files)
        for f in files[:FILES_LIMIT]:
            f["task"] = owner_of(f["path"], r["repo"], tasks)
            if f["path"] in marks:
                f["look"] = marks[f["path"]]
        repos.append({"repo": r["repo"], "base": r["base"], "head": r["head"].replace("refs/heads/", ""),
                      "sha": r["sha"][:12],
                      "files": files[:FILES_LIMIT], "more": max(0, len(files) - FILES_LIMIT)})
    return {"topic": name, "attempt": n, "repos": repos, "problems": problems,
            "tasks": [{"id": t["id"], "title": t.get("title") or t.get("summary"), "repo": t["repo"],
                       "reqs": t["reqs"], "requirements": [{"id": q["id"], "title": q["title"]}
                                                           for q in t.get("requirements") or []],
                       "status": t["status"]} for t in tasks if t["id"] and t["status"] != "retired"]}


def file_diff(home, factory, name, repo, path, n=None):
    """The diff of one changed file, as git prints it. (text, cut?) or (None, reason)."""
    ranges, _, _ = topic_ranges(home, factory, name, n)
    r = next((x for x in ranges if x["repo"] == repo), None)
    if r is None:
        return None, f"no range to compare for repository {repo}"
    if not path or path.startswith(("-", "/")) or "\0" in path or ".." in path.split("/"):
        return None, "not a path inside the repository"
    text = git(r["path"], "diff", "-M", "--no-color", "--no-ext-diff", f"{r['base']}...{r['head']}", "--", path)
    if text is None:
        return None, "git diff failed"
    return text[:DIFF_LIMIT], len(text) > DIFF_LIMIT


def read_or_empty(path):
    try:
        return read(path)
    except OSError:
        return ""


def waiting_items(topics):
    """What waits on the human, most urgent first. Each item says what happened (`title`, `detail`) and what to do
    about it (`action`, and `command` when there is a line to type)."""
    perm, dec, blocked, spec, ship, stalled = [], [], [], [], [], []
    for t in topics:
        name = t["name"]
        if t["phase"] == "dropped":  # the human gave it up: whatever its table and panes still say, nothing waits
            continue
        if t.get("stalled_since"):
            stalled.append({"kind": "stalled", "topic": name, "since": t["stalled_since"],
                            "title": f"{name}: no recorded progress in phase {t['phase']}",
                            "detail": "STATE.md, LOG.md and work/ have not changed. If the orchestrator session "
                                      "ended, resume it.",
                            "action": "Resume the run in a Claude session in this home.",
                            "command": f"/the-factory:run {name}"})
        for p in t["panes"]:
            if p["state"] == "quiet":
                stalled.append({"kind": "stalled", "topic": name, "pane_id": p["id"],
                                "since": p["quiet_since"],
                                "title": f"{p['name'] or p['id']} shows no new output",
                                "detail": p.get("last_line"), "action": "Look at the pane."})
            if p["state"] == "permission":
                perm.append({"kind": "permission", "topic": name, "pane_id": p["id"],
                             "title": f"{p['name'] or p['id']} asks for permission",
                             "detail": p.get("prompt") or p.get("last_line"), "tail": p.get("tail"),
                             "since": p.get("asked_since"),
                             "task": (p["name"] or "").split("-")[0] or None,
                             "action": "Answer the prompt in its pane."})
        if t["phase"] == "awaiting-human" and t["attempts"] and t["attempts"][0]["decision"] == "pending":
            a = t["attempts"][0]
            detail = f"{a['ac_pass']} of {a['ac_total']} AC pass"
            if a["ac_fail"]:
                detail += f", {a['ac_fail']} fail"
            if a["ac_unverified"]:
                detail += f", {a['ac_unverified']} not verified"
            item = {"kind": "decision", "topic": name, "attempt": a["n"], "since": t.get("report_at") or iso_or_none(a.get("mtime")),
                    "not_verified": len(a.get("not_verified") or []), "change": a.get("change"),
                    "title": f"{name}: attempt {a['n']} report is ready", "detail": detail,
                    "action": "Read the report, then type approve or your feedback in the orchestrator session."}
            if t.get("check") and not t["check"]["ok"]:
                item["check_failed"] = len(t["check"]["problems"])
            dec.append(item)
        for k in t["tasks"]:
            if k["status"] == "blocked":
                why = (k.get("result") or {}).get("not_done")
                blocked.append({"kind": "blocked", "topic": name, "task": k["id"], "since": k.get("started_at"),
                                "title": f"{name}: {k['id']} is blocked" + (f" ({k['title']})" if k.get("title") else ""),
                                "detail": why, "work": k["work"],
                                "action": "Read why it stopped" + (f" in {k['work']}" if k["work"] else "")
                                          + ", then tell the orchestrator session how to go on."})
        if t["phase"] == "interview":
            spec.append({"kind": "spec", "topic": name, "title": f"{name}: spec interview", "since": t["updated"],
                         "detail": t["next"],
                         "action": "Answer the questions in the session running the spec command.",
                         "command": f"/the-factory:spec {name}"})
        if t["phase"] == "approved":
            ship.append({"kind": "ship", "topic": name, "title": f"{name}: approved, not shipped yet",
                         "since": t["updated"],
                         "detail": "Nothing is pushed until you run the ship command.",
                         "action": "Ship it from a Claude session in this home.",
                         "command": f"/the-factory:ship {name}"})
    return perm + dec + blocked + spec + ship + stalled


def build_health(home, project):
    """The health ledger by repository: those of the Repos table in its order, then names only the ledger has.
    `error` is there when the file itself cannot be read; a section that cannot be read has its own."""
    found, error = {}, None
    try:
        with open(os.path.join(home, ".the-factory", "HEALTH.md"), encoding="utf-8", newline="") as f:
            found = {s["name"]: s for s in parse_health(f.read(), project["repos"])}
    except FileNotFoundError:  # no check has run in this home
        pass
    except UnicodeDecodeError:
        error = "HEALTH.md: not UTF-8"
    except OSError as e:
        error = f"HEALTH.md: {e.strerror}"
    names = dict.fromkeys([*project["repos"], *found])
    return {"repos": [found.get(n) or health_section(n) for n in names], "error": error}


def build_state(home, rex, now=None):
    factory = os.path.join(home, ".the-factory")
    try:
        project = parse_project(read(os.path.join(factory, "PROJECT.md")))
    except OSError:
        project = parse_project("")
    blocks = rex.blocks()
    topics = []
    for name in topic_names(factory):
        try:
            topics.append(build_topic(factory, name, project, blocks, rex, now))
        except Exception as e:  # one bad topic must not take the page down
            topics.append({"name": name, "phase": None, "tasks": [], "panes": [], "attempts": [], "log": [],
                           "repos": [], "timeline": [], "non_goals": [], "errors": [f"could not read topic: {e}"]})
    waiting = waiting_items(topics)
    for t in topics:
        t["waiting"] = [w for w in waiting if w["topic"] == t["name"]]
    return {
        "home": os.path.abspath(home), "mode": project["mode"], "language": project["language"],
        "panes_mode": project["panes_mode"], "repos": project["repos"], "generated_at": now_iso(),
        "budget_usd": project.get("topic_budget_usd"),
        "rex": {"available": blocks is not None, "blocks": blocks or []},
        "waiting": waiting, "topics": topics, "health": build_health(home, project),
    }


def watch_signature(home):
    """(path, mtime, size) of every file the state is built from."""
    factory = os.path.join(home, ".the-factory")
    paths = [os.path.join(factory, "PROJECT.md"), os.path.join(factory, "HEALTH.md")]
    for name in topic_names(factory):
        tdir = os.path.join(factory, name)
        paths += [os.path.join(tdir, n) for n in ("STATE.md", "LOG.md", "events.jsonl", "usage.jsonl")]
        paths += [p for _, p in attempt_files(tdir)]
    sig = []
    for p in paths:
        try:
            s = os.stat(p)
            sig.append((p, s.st_mtime_ns, s.st_size))
        except OSError:
            sig.append((p, None, None))
    return tuple(sig)


# ---------- HTTP ----------

class Handler(BaseHTTPRequestHandler):
    server_version = "the-factory-dashboard"

    def log_message(self, fmt, *args):
        pass

    def send_json(self, obj, code=200):
        body = json.dumps(obj).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def foreign_host(self):
        """True, after answering 403, when Host is not this server: a page that rebinds its own name to 127.0.0.1 gets nothing."""
        port = self.server.server_address[1]
        if self.headers.get("Host") in (f"127.0.0.1:{port}", f"localhost:{port}"):
            return False
        self.send_json({"error": "foreign host"}, 403)
        return True

    def do_GET(self):
        if self.foreign_host():
            return
        path = urlparse(self.path).path
        try:
            if path in ("/", "/index.html"):
                return self.send_file("index.html")
            if path.startswith("/ui/"):
                return self.send_file(unquote(path[len("/ui/"):]))
            if path == "/api/state":
                return self.send_json(build_state(self.server.home, self.server.rex))
            if path == "/api/events":
                return self.events()
            m = re.fullmatch(r"/api/topics/([^/]+)/attempts/([^/]+)", path)
            if m:
                return self.attempt(unquote(m.group(1)), m.group(2))
            m = re.fullmatch(r"/api/topics/([^/]+)/shots/([^/]+)", path)
            if m:
                return self.shot(unquote(m.group(1)), unquote(m.group(2)))
            m = re.fullmatch(r"/api/topics/([^/]+)/(changes|diff)", path)
            if m:
                return self.changes(unquote(m.group(1)), m.group(2), parse_qs(urlparse(self.path).query))
            self.send_json({"error": "not found"}, 404)
        except (BrokenPipeError, ConnectionResetError):
            pass
        except Exception as e:
            self.send_json({"error": f"internal error: {e}"}, 500)

    def send_file(self, rel):
        root = os.path.realpath(UI_DIR)
        full = os.path.realpath(os.path.join(root, rel))
        if not full.startswith(root + os.sep) or not os.path.isfile(full):
            return self.send_json({"error": "not found"}, 404)
        with open(full, "rb") as f:
            body = f.read()
        self.send_response(200)
        self.send_header("Content-Type", CONTENT_TYPES.get(os.path.splitext(full)[1], "application/octet-stream"))
        self.send_header("Cache-Control", "no-cache")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def attempt(self, topic, n):
        factory = os.path.join(self.server.home, ".the-factory")
        if topic not in topic_names(factory):
            return self.send_json({"error": f"unknown topic: {topic}"}, 404)
        if not re.fullmatch(r"\d+", n):
            return self.send_json({"error": "attempt must be an integer"}, 404)
        path = os.path.join(factory, topic, "attempts", f"{int(n)}.md")
        if not os.path.isfile(path):
            return self.send_json({"error": f"no attempt {int(n)} for {topic}"}, 404)
        text = read(path)
        tdir = os.path.join(factory, topic)
        latest = max((k for k, _p in attempt_files(tdir)), default=None) == int(n)
        self.send_json(dict({"topic": topic, "n": int(n)}, **parse_attempt(text), markdown=text,
                            shots=shots(tdir) if latest else []))

    def shot(self, topic, name):
        """One screenshot from the topic's work/ui/. The name is a bare file name; nothing else is served."""
        factory = os.path.join(self.server.home, ".the-factory")
        if topic not in topic_names(factory) or not SHOT_NAME.fullmatch(name):
            return self.send_json({"error": "not found"}, 404)
        full = os.path.join(factory, topic, "work", "ui", name)
        if not os.path.isfile(full):
            return self.send_json({"error": "not found"}, 404)
        with open(full, "rb") as f:
            body = f.read()
        self.send_response(200)
        self.send_header("Content-Type", "image/png")
        self.send_header("Cache-Control", "no-cache")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def changes(self, topic, what, query):
        """The files a topic changed, or one file's diff. `attempt=<n>` reads the range that attempt's report
        names; without it, the topic branches as they stand now."""
        home = self.server.home
        factory = os.path.join(home, ".the-factory")
        if topic not in topic_names(factory):
            return self.send_json({"error": f"unknown topic: {topic}"}, 404)
        n = (query.get("attempt") or [None])[0]
        if n is not None:
            if not re.fullmatch(r"\d+", n) or not os.path.isfile(os.path.join(factory, topic, "attempts", f"{int(n)}.md")):
                return self.send_json({"error": f"no attempt {n} for {topic}"}, 404)
            n = int(n)
        if what == "changes":
            return self.send_json(topic_changes(home, factory, topic, n))
        repo, path = (query.get("repo") or [""])[0], (query.get("path") or [""])[0]
        text, cut = file_diff(home, factory, topic, repo, path, n)
        if text is None:
            return self.send_json({"error": cut}, 404)
        self.send_json({"topic": topic, "attempt": n, "repo": repo, "path": path, "diff": text, "cut": bool(cut)})

    def events(self):
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Connection", "keep-alive")
        self.end_headers()
        home, rex = self.server.home, self.server.rex
        # shortcut: polls stat() once a second instead of using FSEvents/inotify; fine for a handful of topics.
        sig, last_key, last_build, last_ping = None, None, 0.0, time.monotonic()
        while not self.server.stopping:
            now = time.monotonic()
            new_sig = watch_signature(home)
            if new_sig != sig or now - last_build >= 3:
                sig, last_build = new_sig, now
                state = build_state(home, rex)
                key = json.dumps(dict(state, generated_at=None), sort_keys=True)
                if key != last_key:
                    last_key = key
                    self.wfile.write(b"event: state\ndata: " + json.dumps(state).encode() + b"\n\n")
                    self.wfile.flush()
            if now - last_ping >= 15:
                last_ping = now
                self.wfile.write(b": ping\n\n")
                self.wfile.flush()
            time.sleep(1)

    def do_POST(self):
        if self.foreign_host():
            return
        path = urlparse(self.path).path
        if path != "/api/focus":
            return self.send_json({"error": "not found"}, 404)
        origin = self.headers.get("Origin")
        port = self.server.server_address[1]
        if origin is not None and origin not in (f"http://127.0.0.1:{port}", f"http://localhost:{port}"):
            return self.send_json({"ok": False, "error": "foreign origin"}, 403)
        try:
            length = int(self.headers.get("Content-Length") or 0)
            body = json.loads(self.rfile.read(min(length, 65536)) or b"{}")
            pane_id = body.get("pane_id")
        except (ValueError, AttributeError):
            return self.send_json({"ok": False, "error": "body must be JSON {\"pane_id\": ...}"}, 400)
        blocks = self.server.rex.blocks(fresh=True)
        if blocks is None:
            return self.send_json({"ok": False, "error": "rex is not available"}, 503)
        if not isinstance(pane_id, str) or pane_id not in {b["id"] for b in blocks}:
            return self.send_json({"ok": False, "error": "unknown pane id"}, 404)
        if not self.server.rex.focus(pane_id):
            return self.send_json({"ok": False, "error": "rex focus failed"}, 502)
        self.send_json({"ok": True})


class DashboardServer(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self, addr, home, rex):
        super().__init__(addr, Handler)
        self.home, self.rex, self.stopping = home, rex, False

    def shutdown(self):
        self.stopping = True
        super().shutdown()

    def handle_error(self, request, client_address):
        """A browser dropping a connection is not an error worth a traceback."""
        if isinstance(sys.exc_info()[1], (ConnectionError, TimeoutError)):
            return
        super().handle_error(request, client_address)


def find_home(start):
    d = os.path.abspath(start)
    while True:
        if os.path.isfile(os.path.join(d, ".the-factory", "PROJECT.md")):
            return d
        parent = os.path.dirname(d)
        if parent == d:
            return None
        d = parent


def make_server(home, port, rex=None):
    """Bind to port, or the next 10 ports if taken."""
    for p in range(port, port + 11):
        try:
            return DashboardServer(("127.0.0.1", p), home, rex or Rex())
        except OSError:
            continue
    raise OSError(f"ports {port}-{port + 10} are all taken")


def main():
    ap = argparse.ArgumentParser(description="the-factory dashboard")
    ap.add_argument("--home", help="factory home (folder holding .the-factory/)")
    ap.add_argument("--port", type=int, default=8765)
    a = ap.parse_args()
    home = a.home or find_home(os.getcwd())
    if not home or not os.path.isdir(os.path.join(home, ".the-factory")):
        raise SystemExit("no factory home: pass --home <folder holding .the-factory/>")
    srv = make_server(os.path.abspath(home), a.port)
    print(f"the-factory dashboard: http://127.0.0.1:{srv.server_address[1]}/", flush=True)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        srv.stopping = True
        srv.server_close()


if __name__ == "__main__":
    main()
