#!/usr/bin/env python3
"""The record of a topic: every change is one line in events.jsonl, and STATE.md is rebuilt from those lines.

    python3 ledger.py <command> <home> <topic> [arguments]        (`ledger.py <command> --help` lists them)

    init  phase  set  repo                    the topic: its phase, the lines and the Repos table of STATE.md
    plan  task  card                          make cards: implementation tasks, and work for the other roles
    start  return  gate  merge  verify        one run of a card, and what came of it
    retry  retire  ask  answer  note          decisions, questions and remarks
    cards  log                                read only
    migrate                                   turn a topic of the old format into this one

<home> is the folder that contains .the-factory/. Writes only <home>/.the-factory/<topic>/events.jsonl, which is
only ever appended to, and STATE.md. Exit 0 done. Exit 1 refused: one line on standard output, nothing changed.
Exit 2 a usage error or a missing topic: one line on standard error. Exit 3 (`gate` only) the gate ran and failed.

`return`, `gate`, `merge` and `verify` are in ledger_runs.py, `migrate` is in ledger_migrate.py. Both get this module
as `core` and do not import it. What they use:

    core.load(home, topic)              the topic as its events leave it, a View. Takes no write lock
    core.record(home, topic, decide)    the one way to write. Under the topic's lock it reads the events, calls
                                        decide(view), moves `waiting` cards whose predecessors are done to `ready`,
                                        appends the new events and rewrites STATE.md. decide adds events with
                                        view.add(...). If it adds none, nothing is written. If it raises Refused,
                                        nothing is written. Returns the View. Do not nest calls; do slow work
                                        (check.py, git) before the call, not inside decide
    core.refuse(reason)                 raise Refused: main prints the one line and exits 1
    core.read_events(home, topic)       the events as a list of dicts, [] when there is no events.jsonl
    core.now()                          this moment as events write it (2027-01-02T03:04:05.678Z)
    core.topic_dir(home, topic)         the topic's folder
    core.format_of(home, topic)         "2" new format, "1" old, any other text an unknown one, None no record
    core.refuse_format(topic, found)    refuse a topic whose format is not "2", with the agreed line

    view.card(id)                       the card as a dict, refused when there is none. Keys: id, kind, role, title,
                                        repo, reqs, owns, after, parallel, model, origin, state, since, runs (the
                                        number of the current run), problems (failures so far), replaced_by, asked_from,
                                        question, began, merged, verified (its `verified` events)
    view.cards                          every card by id, in the order they were made
    view.phase, view.header, view.repos the header lines as text; Repos rows as {name: {branch, base, approved-tree}}
    view.rounds()                       (attempt, fix-round) as integers
    view.check(event, id, to)           refuse the move when the table of moves does not have it
    view.add(event, id="-", to=None, reason="", actor="orchestrator", **extra)
                                        check the move, then add the event. `to` left out means no move. `extra` are
                                        the keys of that event. time, topic and from are filled in
    view.column(after, id="")           `ready` or `waiting`, from the list of predecessors
"""
import argparse
import contextlib
import fcntl
import importlib
import json
import os
import re
import sys
from datetime import datetime, timezone

import check

FORMAT = "2"
TEMPLATE = os.path.join(os.path.dirname(os.path.abspath(__file__)), os.pardir, "templates", "STATE.md")
PHASES = ("spec", "interview", "plan", "build", "simplify", "verify", "report", "awaiting-human", "approved",
          "shipped", "dropped")
FIELDS = ("scale", "attempt", "fix-round", "next", "panes")
NUMBERS = ("attempt", "fix-round")
REPO_COLUMNS = ("branch", "base", "approved-tree")
TASK_ROLES = ("implementer", "test-writer")
PREFIX = {"planner": "P", "verifier": "V", "simplifier": "S", "spec-critic": "C", "explorer": "E", "librarian": "L",
          "designer": "D", "risk-reviewer": "K", "ui-reviewer": "U"}
FAILED = ("problem", "failed")

# event -> (columns a card may leave, columns it may enter). `same` is an event that leaves the card where it is.
# `created` and `answered` depend on more than this; see View.check.
MOVES = {
    "ready": (("waiting",), ("ready",)),
    "started": (("ready",), ("running",)),
    "returned": (("running",), ("same", "done", "problem", "failed", "ready")),
    "gate": (("running",), ("same", "problem", "failed")),
    "merged": (("running",), ("done",)),
    "verified": (("done",), ("same",)),
    "retried": (FAILED, ("ready",)),
    "retired": (("waiting", "ready", "running", "problem", "failed", "needs-human"), ("retired",)),
    "asked": (("ready", "running", "problem", "failed"), ("needs-human",)),
    "answered": (("needs-human",), ("ready", "running", "problem", "failed")),
}
MIGRATED_COLUMNS = ("waiting", "ready", "running", "needs-human", "problem", "done", "retired")


class Refused(Exception):
    """The command is not allowed. Its text is the one line the user sees."""


class Usage(Exception):
    """The command cannot be run as given: exit 2."""


def refuse(reason):
    raise Refused(reason)


def now():
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z"


# ---------- files ----------

def topic_dir(home, topic):
    return os.path.join(os.path.abspath(home), ".the-factory", topic)


@contextlib.contextmanager
def locked(folder, mode):
    """Hold the topic folder itself, so that no lock file is left in it."""
    fd = os.open(folder, os.O_RDONLY)
    try:
        fcntl.flock(fd, mode)
        yield
    finally:
        os.close(fd)


def format_of(home, topic):
    folder = topic_dir(home, topic)
    text = check.read(os.path.join(folder, "STATE.md"))
    if text is None:
        return FORMAT if os.path.exists(os.path.join(folder, "events.jsonl")) else None
    for line in text.splitlines():
        if line.startswith("## "):
            break
        if line.startswith("format:"):
            return line[len("format:"):].strip()
    return "1"


def refuse_format(topic, found):
    if found is None:
        refuse("%s has no STATE.md and no events.jsonl; run `ledger.py init` first" % topic)
    if found == "1":
        refuse("%s is a topic of the old format; run `ledger.py migrate <home> %s` first" % (topic, topic))
    if found != FORMAT:
        refuse("%s: format %s: 이 플러그인 버전이 모르는 형식" % (topic, found))


def read_events(home, topic):
    try:
        with open(os.path.join(topic_dir(home, topic), "events.jsonl"), "rb") as f:
            data = f.read()
    except FileNotFoundError:
        return []
    events = []
    lines = data.split(b"\n")
    if lines.pop():
        refuse("events.jsonl ends in the middle of a line (line %d)" % (len(lines) + 1))
    for number, line in enumerate(lines, 1):
        try:
            event = json.loads(line.decode("utf-8"))
        except ValueError:
            event = None
        if not isinstance(event, dict):
            refuse("events.jsonl line %d is not a JSON object" % number)
        events.append(event)
    return events


def encode(event):
    text = json.dumps(event, ensure_ascii=False)
    # Characters some readers take for the end of a line.
    for char in "\x85\u2028\u2029":
        text = text.replace(char, "\\u%04x" % ord(char))
    return text.encode("utf-8", "backslashreplace") + b"\n"


def append(folder, events):
    """Add the lines at the end of events.jsonl: all of them, or none when writing fails."""
    with open(os.path.join(folder, "events.jsonl"), "ab", buffering=0) as f:
        size = f.seek(0, os.SEEK_END)
        data = memoryview(b"".join(encode(e) for e in events))
        try:
            while data:
                data = data[f.write(data):]
        except OSError:
            f.truncate(size)
            raise


def replace(path, text):
    tmp = path + ".tmp"
    with open(tmp, "wb") as f:
        f.write(text.encode("utf-8", "backslashreplace"))
    os.replace(tmp, path)


# ---------- the topic its events describe ----------

class View:
    def __init__(self, topic, events):
        self.topic = topic
        self.phase = "-"
        self.header = {"scale": "-", "attempt": "1", "fix-round": "0", "panes": "-", "next": "-"}
        self.repos = {}
        self.cards = {}
        self.updated = ""
        self.new = []
        self.time = None
        for number, event in enumerate(events, 1):
            try:
                self.apply(event)
            except (KeyError, TypeError, AttributeError) as e:
                refuse("events.jsonl line %d cannot be read as an event (%s: %s)" % (number, type(e).__name__, e))

    def card(self, card):
        return self.cards.get(card) or refuse("%s has no card %s" % (self.topic, card))

    def rounds(self):
        for key in NUMBERS:
            if not self.header[key].isdecimal():
                refuse("%s is not a number: %s" % (key, self.header[key]))
        return tuple(int(self.header[key]) for key in NUMBERS)

    def apply(self, e):
        name, moved = e["event"], e["from"] != e["to"]
        self.updated = e["time"]
        if e["card"] == "-":
            self.phase = e["to"]
            if name == "set":
                if e["field"] in self.header:
                    self.header[e["field"]] = e["value"]
                elif e["field"].startswith("repo."):
                    repo, column = e["field"][len("repo."):].rsplit(".", 1)
                    self.repos.setdefault(repo, dict.fromkeys(REPO_COLUMNS, "-"))[column] = e["value"]
            elif name == "migrated":
                self.header.update((key, e[key]) for key in FIELDS)
                self.repos = {r["repo"]: {c: r[c] for c in REPO_COLUMNS} for r in e["repos"]}
            return
        if name == "created":
            migrated = e["actor"] == "migrate"
            c = {k: e[k] for k in ("kind", "role", "title", "repo", "reqs", "owns", "after", "parallel", "model",
                                   "origin")}
            c.update(id=e["card"], runs=int(migrated and e["to"] == "running"), problems=0, replaced_by=[],
                     asked_from="", question="", verified=[],
                     began=e["to"] not in ("waiting", "ready"),
                     merged=migrated and e["to"] == "done" and not e["reason"])
            self.cards[e["card"]] = c
        c = self.cards[e["card"]]
        if moved:
            c["state"], c["since"] = e["to"], e["time"]
        # Coming back to `problem` with an answer is not another failure.
        if moved and e["to"] in FAILED and name != "answered":
            c["problems"] += 1
        if name == "started":
            c["runs"] += 1
            c["began"] = True
        elif name == "merged":
            c["merged"] = True
        elif name == "verified":
            c["verified"].append(e)
        elif name == "retired":
            c["replaced_by"] = e["replaced_by"]
        elif name == "asked":
            c["asked_from"], c["question"] = e["from"], e["text"]
        elif name == "set":
            c[e["field"]] = e["value"]

    # -- what comes next

    def column(self, after, card=""):
        """`ready` when every predecessor is done. A retired one is read as the cards that replaced it, except `card`
        itself: a card that took over its own predecessor does not wait for itself."""
        queue, seen = list(after), {card}
        while queue:
            one = queue.pop()
            if one in seen:
                continue
            seen.add(one)
            c = self.cards.get(one)
            if c and c["state"] == "retired":
                queue += c["replaced_by"]
            elif not c or c["state"] != "done":
                return "waiting"
        return "ready"

    def check(self, event, card, to):
        c = self.card(card)
        state = c["state"]
        if event in ("note", "set"):
            # A plan that gives an unstarted card a predecessor takes it out of `ready`.
            allowed = to == state or (event == "set" and (state, to) == ("ready", "waiting"))
        else:
            leave, enter = MOVES[event]
            allowed = state in leave and ("same" if to == state else to) in enter
            if event == "answered":
                allowed = allowed and to == c["asked_from"]
        if not allowed:
            refuse("%s is %s; `%s` cannot move it to %s" % (card, state, event, to)
                   if to != state else "%s is %s; `%s` is not possible there" % (card, state, event))
        if c["kind"] == "process" and (event in ("gate", "merged", "verified") or to == "failed"):
            refuse("%s is the work of a %s; `%s` to %s is only for implementation tasks" % (card, c["role"], event, to))
        if c["kind"] == "task" and event == "returned" and to == "done":
            refuse("%s is an implementation task; only `merged` makes it done" % card)

    def add(self, event, card="-", to=None, reason="", actor="orchestrator", **extra):
        if card == "-":
            start = self.phase
        elif event == "created":
            start = "-"
            if card in self.cards:
                refuse("%s already exists (%s); an id is used once" % (card, self.cards[card]["state"]))
            if to not in (MIGRATED_COLUMNS if actor == "migrate" else ("waiting", "ready")):
                refuse("%s cannot be created as %s" % (card, to))
        else:
            start = self.card(card)["state"]
            self.check(event, card, to or start)
        self.time = self.time or now()
        e = {"time": self.time, "topic": self.topic, "card": card, "event": event, "from": start, "to": to or start,
             "actor": actor, "reason": reason}
        e.update(extra)
        self.apply(e)
        self.new.append(e)

    def settle(self):
        for card, c in self.cards.items():
            if c["state"] == "waiting" and self.column(c["after"], card) == "ready":
                self.add("ready", card, "ready", actor="ledger")

    # -- what people and other scripts read

    def verification(self, card):
        fixes = [c["id"] for c in self.cards.values() if card in c["origin"]]
        found = {"mark": "none", "attempt": None, "fix_round": None, "fix_card": fixes[-1] if fixes else ""}
        events = self.cards[card]["verified"]
        if events:
            failed = [e for e in events if "FAIL" in e["verdicts"].values()]
            e = (failed or events)[-1]
            mark = "failed" if failed else "unverified" if "UNVERIFIED" in e["verdicts"].values() else "passed"
            found.update(mark=mark, attempt=e["attempt"], fix_round=e["fix_round"])
        return found

    def as_json(self):
        out = []
        for card, c in self.cards.items():
            row = {k: c[k] for k in ("id", "kind", "role", "title", "repo", "state", "since", "runs", "problems",
                                     "reqs", "after", "origin", "replaced_by")}
            row["question"] = c["question"] if c["state"] == "needs-human" else ""
            row["verification"] = self.verification(card)
            out.append(row)
        return out

    def state_md(self):
        """templates/STATE.md with this topic's values and rows in it."""
        with open(TEMPLATE, encoding="utf-8") as f:
            text = f.read()
        repos = [[name] + [r[c] for c in REPO_COLUMNS] for name, r in self.repos.items()]
        tasks = [[c["id"], c["repo"], ", ".join(c["reqs"]), c["role"], c["model"], c["owns"], ", ".join(c["after"]),
                  c["parallel"], c["state"], "yes" if c["merged"] else "-", "-"]
                 for c in self.cards.values() if c["kind"] == "task"]
        for columns, rows in ((("repo",) + REPO_COLUMNS, repos), (check.TASK_COLUMNS, tasks)):
            head = "| %s |\n|%s\n" % (" | ".join(columns), " --- |" * len(columns))
            before, after = text.split(head)
            text = before + head + "".join("| %s |\n" % " | ".join(line(v) for v in row) for row in rows) + after
        values = dict(self.header, format=FORMAT, phase=self.phase, updated=self.updated)
        text = text.replace("<topic>", self.topic, 1)
        for key, value in values.items():
            text = re.sub(r"^%s:.*$" % key, lambda _: "%s: %s" % (key, line(value)), text, count=1, flags=re.M)
        return text


def line(value):
    """A value on one line of STATE.md. An opened comment would hide everything below it from check.py."""
    return check.squash(value).replace("<!--", "< !--") or "-"


def load(home, topic):
    with locked(topic_dir(home, topic), fcntl.LOCK_SH):
        return View(topic, read_events(home, topic))


def record(home, topic, decide):
    folder = topic_dir(home, topic)
    with locked(folder, fcntl.LOCK_EX):
        view = View(topic, read_events(home, topic))
        decide(view)
        if view.new:
            view.settle()
            state = view.state_md()
            append(folder, view.new)
            replace(os.path.join(folder, "STATE.md"), state)
    return view


# ---------- checks on what was given ----------

def cell(value, what):
    """Text that goes into a table of STATE.md as it is."""
    if "|" in value or len(value.splitlines()) > 1:
        refuse("%s cannot hold `|` or a line break: %s" % (what, check.squash(value)))
    return "" if check.blank(value) else value.strip()


def known_tasks(ids, view, what, more=()):
    for one in ids:
        if one not in more and view.cards.get(one, {}).get("kind") != "task":
            refuse("%s names %s, which is not an implementation task of this topic" % (what, one))


def task_values(card, role, repo, reqs, owns, after, parallel, model):
    """The planned values of an implementation task, as its `created` event holds them."""
    if not check.TASK_ID.fullmatch(card):
        refuse("not a task id: %s" % (check.squash(card) or "(empty)"))
    if role not in TASK_ROLES:
        refuse("%s: agent is %s, not one of %s" % (card, role or "empty", ", ".join(TASK_ROLES)))
    if parallel not in ("yes", "no"):
        refuse("%s: parallel is %s, not yes or no" % (card, parallel))
    values = {"role": role, "repo": cell(repo, "%s: repo" % card), "reqs": check.items(cell(reqs, "%s: reqs" % card)),
              "owns": cell(owns, "%s: owns" % card), "after": check.items(after), "parallel": parallel,
              "model": cell(model, "%s: model/effort" % card)}
    if card in values["after"]:
        refuse("%s comes after itself" % card)
    return values


def create_task(view, card, values, title="", origin=()):
    view.add("created", card, view.column(values["after"], card), kind="task", title=title, origin=list(origin),
             **values)


# ---------- commands ----------

def do_init(home, topic, args):
    folder = topic_dir(home, topic)
    if not os.path.isdir(os.path.dirname(folder)):
        raise Usage("no .the-factory folder in %s" % home)
    os.makedirs(folder, exist_ok=True)
    found = format_of(home, topic)
    if found not in (None, FORMAT):
        refuse_format(topic, found)

    def decide(view):
        for name in ("STATE.md", "events.jsonl"):
            if os.path.exists(os.path.join(folder, name)):
                refuse("%s already has %s" % (topic, name))
        view.add("phase", to="spec")
    record(home, topic, decide)


def do_phase(view, args):
    if args.to not in PHASES:
        refuse("unknown phase %s; one of %s" % (check.squash(args.to), ", ".join(PHASES)))
    view.add("phase", to=args.to, reason=args.reason)


def do_set(view, args):
    if args.field in NUMBERS and not re.fullmatch(r"[0-9]+", args.value):
        refuse("%s takes a number, not %s" % (args.field, check.squash(args.value)))
    view.add("set", field=args.field, value=args.value)


def do_repo(view, args):
    name = cell(args.name, "the repository name") or refuse("the repository name is empty")
    given = {"branch": args.branch, "base": args.base, "approved-tree": args.approved_tree}
    if all(v is None for v in given.values()):
        raise Usage("repo: give at least one of --branch, --base, --approved-tree")
    row = view.repos.get(name)
    for column, value in given.items():
        if value is None:
            continue
        value = cell(value, column) or "-"
        if row is None or row[column] != value:
            view.add("set", field="repo.%s.%s" % (name, column), value=value)


def read_plan(path):
    """{id: (values, title or None)} and {replaced id: [ids]} of a planner's work file."""
    text = check.read(path)
    if text is None:
        refuse("cannot read %s" % path)
    section = re.search(r"^## Tasks[ \t]*$(.*?)(?=^## |\Z)", text, flags=re.M | re.S)
    found = check.table(section.group(1), check.TASK_COLUMNS[:3]) if section else None
    rows, replaced = {}, {}
    for r in found or ():
        if check.blank(r[0]):
            continue
        card = r[0].strip("`")
        if len(r) not in (len(check.TASK_COLUMNS), len(check.TASK_COLUMNS) + 1):
            refuse("%s: the row has %d cells, not the %d of the Tasks table with or without `replaces`"
                   % (card, len(r), len(check.TASK_COLUMNS)))
        if card in rows:
            refuse("%s has two rows" % card)
        _, repo, reqs, role, model, owns, after, parallel = r[:8]
        values = task_values(card, role, repo, reqs, owns, after, "no" if check.blank(parallel) else parallel, model)
        title = re.search(r"^###[ \t]+%s[ \t]+(\S.*?)[ \t]*$" % re.escape(card), text, flags=re.M)
        rows[card] = (values, title.group(1) if title else None)
        for old in dict.fromkeys(check.items(r[11]) if len(r) > 11 else ()):
            replaced.setdefault(old, []).append(card)
    if not rows:
        refuse("no task rows under `## Tasks` in %s" % path)
    return rows, replaced


def do_plan(view, args):
    rows, replaced = read_plan(args.source)
    changes = []
    for card, (values, title) in rows.items():
        known_tasks(values["after"], view, "%s: after" % card, rows)
        old = view.cards.get(card)
        if old is None:
            continue
        if old["kind"] != "task" or old["state"] == "retired":
            refuse("%s is already used by a %s card; give the new task another id"
                   % (card, "retired" if old["state"] == "retired" else old["role"]))
        # A file with no brief for a card says nothing about its title.
        planned = dict(values) if title is None else dict(values, title=title)
        changed = [(field, value) for field, value in planned.items() if old[field] != value]
        if changed and old["began"]:
            refuse("%s has already started; its %s cannot change" % (card, ", ".join(f for f, _ in changed)))
        changes += [(card, field, value) for field, value in changed]
    for old in replaced:
        if old in rows:
            refuse("%s has a row of its own and is also in `replaces`" % old)
    known_tasks(replaced, view, "replaces")

    for card, (values, title) in rows.items():
        if card not in view.cards:
            create_task(view, card, values, title or "")
    for old, by in replaced.items():
        c = view.cards[old]
        if c["state"] == "retired" and set(by) <= set(c["replaced_by"]):
            continue
        view.add("retired", old, "retired", replaced_by=by)
    for card, field, value in changes:
        to = view.cards[card]["state"]
        if field == "after" and view.column(value, card) == "waiting":
            if to == "needs-human":
                refuse("%s waits for an answer; record it before giving the card a predecessor" % card)
            to = "waiting"
        view.add("set", card, to, field=field, value=value)


def do_task(view, args):
    values = task_values(args.card, args.role, args.repo, args.reqs, args.owns, args.after, args.parallel, args.model)
    origin = check.items(args.origin)
    known_tasks(values["after"], view, "--after")
    known_tasks(origin, view, "--origin")
    create_task(view, args.card, values, args.title, origin)


def do_card(view, args):
    prefix, number = PREFIX[args.role], 1
    while "%s%d" % (prefix, number) in view.cards:
        number += 1
    view.add("created", "%s%d" % (prefix, number), "ready", kind="process", role=args.role, title=args.title,
             repo=args.repo, reqs=[], owns="", after=[], parallel="no", model="", origin=[])


def do_start(view, args):
    c = view.card(args.card)
    view.add("started", args.card, "running", run=c["runs"] + 1, role=c["role"], model=args.model,
             session=args.session)


def do_retry(view, args):
    view.card(args.card)
    if not args.reason.strip():
        refuse("retry needs a reason")
    view.add("retried", args.card, "ready", reason=args.reason)


def do_retire(view, args):
    by = check.items(args.by)
    view.card(args.card)
    for one in by:
        view.card(one)
    if args.card in by:
        refuse("%s cannot replace itself" % args.card)
    view.add("retired", args.card, "retired", reason=args.reason, replaced_by=by)


def do_ask(view, args):
    view.add("asked", args.card, "needs-human", kind=args.kind, text=args.text)


def do_answer(view, args):
    c = view.card(args.card)
    if c["state"] != "needs-human":
        refuse("%s is %s; there is no open question" % (args.card, c["state"]))
    view.add("answered", args.card, c["asked_from"], text=args.text)


def do_note(view, args):
    view.add("note", args.card if args.card is not None else "-", kind=args.kind, text=args.text)


def show_cards(home, topic, args):
    cards = load(home, topic).as_json()
    if args.json:
        print(json.dumps(cards, ensure_ascii=False, indent=1))
        return
    for c in cards:
        print("  ".join([c["id"], c["state"], c["role"], check.squash(c["title"])]).rstrip())


def show_log(home, topic, args):
    with locked(topic_dir(home, topic), fcntl.LOCK_SH):
        events = read_events(home, topic)
    view = View(topic, events)
    if args.card is not None:
        view.card(args.card)
    for e in events:
        if (e["event"] == "set" and not args.all) or (args.card is not None and e["card"] != args.card):
            continue
        move = e["event"] if e["from"] == e["to"] else "%s %s -> %s" % (e["event"], e["from"], e["to"])
        print("  ".join([e["time"], e["card"], move, e["actor"], check.squash(e["reason"])]).rstrip())


WRITES = {"phase": do_phase, "set": do_set, "repo": do_repo, "plan": do_plan, "task": do_task, "card": do_card,
          "start": do_start, "retry": do_retry, "retire": do_retire, "ask": do_ask, "answer": do_answer,
          "note": do_note}


# ---------- command line ----------

class Parser(argparse.ArgumentParser):
    def error(self, message):
        raise Usage(message)


def parser():
    top = Parser(prog="ledger.py", description="Record what happens in a topic and rebuild its STATE.md.")
    commands = top.add_subparsers(dest="command", required=True, metavar="<command>")

    def command(name, text, *arguments):
        p = commands.add_parser(name, help=text, description=text, allow_abbrev=False)
        p.add_argument("home", help="the folder that contains .the-factory/")
        p.add_argument("topic")
        for flag, options in arguments:
            p.add_argument(flag, **options)

    def need(flag, **options):
        return flag, dict(options, required=True)

    def may(flag, **options):
        return flag, dict({"default": ""}, **options)

    def switch(flag):
        return flag, {"action": "store_true"}

    card, reason = ("card", {}), need("--reason")
    command("init", "make the STATE.md of a new topic")
    command("phase", "change the phase", ("to", {"metavar": "<phase>"}), may("--reason"))
    command("set", "write a header line", ("field", {"choices": FIELDS}), ("value", {}))
    command("repo", "add or change a row of the Repos table", ("name", {}),
            *[may("--" + c, default=None) for c in REPO_COLUMNS])
    command("plan", "make the cards of a planner's work file", need("--from", dest="source", metavar="<work file>"))
    command("task", "make one implementation card", card, need("--repo"), need("--reqs"),
            need("--role", choices=TASK_ROLES), need("--owns"), may("--model"), may("--after"),
            may("--parallel", choices=("yes", "no"), default="no"), may("--title"), may("--origin"))
    command("card", "make a card for the work of another role and print its id",
            need("--role", choices=tuple(PREFIX)), may("--repo"), may("--title"))
    command("start", "a run starts", card, may("--model"), may("--session"))
    command("return", "a run ended", card, need("--work"), may("--brief", default=None))
    command("gate", "run and record the task gate", card, need("--since"), switch("--fix"))
    command("merge", "the task is merged: done", card, need("--commit"))
    command("verify", "attach a verifier's verdicts to the done cards", need("--work"))
    command("retry", "run a problem or failed card again", card, reason)
    command("retire", "replace or drop a card", card, may("--by"), reason)
    command("ask", "the card needs the human's answer", card, need("--kind"), need("--text"))
    command("answer", "the human answered", card, need("--text"))
    command("note", "record a remark", may("--card", default=None), need("--kind"), need("--text"))
    command("cards", "print the cards", switch("--json"))
    command("log", "print the events", may("--card", default=None), switch("--all"))
    command("migrate", "turn a topic of the old format into this one")
    return top


def other(name):
    try:
        return importlib.import_module(name)
    except ImportError as e:
        raise Usage("cannot load %s.py: %s" % (name, e))


def run(argv):
    args = parser().parse_args(argv)
    command, home, topic = args.command, args.home, args.topic
    if topic in ("", ".", "..") or os.path.basename(topic) != topic:
        raise Usage("not a topic name: %s" % topic)
    if command == "init":
        do_init(home, topic, args)
        return 0
    folder = topic_dir(home, topic)
    if not os.path.isdir(folder):
        raise Usage("no topic folder %s" % folder)
    core = sys.modules[__name__]
    if command == "migrate":
        return other("ledger_migrate").run(core, home, topic)
    refuse_format(topic, format_of(home, topic))
    if not os.path.exists(os.path.join(folder, "events.jsonl")):
        refuse("%s has a STATE.md of this format but no events.jsonl to rebuild it from" % topic)
    if command in ("return", "gate", "merge", "verify"):
        return other("ledger_runs").run(core, command, home, topic, args)
    if command == "cards":
        show_cards(home, topic, args)
    elif command == "log":
        show_log(home, topic, args)
    else:
        view = record(home, topic, lambda view: WRITES[command](view, args))
        if command == "card":
            print(view.new[0]["card"])
    return 0


def main(argv):
    for stream in (sys.stdout, sys.stderr):
        stream.reconfigure(encoding="utf-8", errors="backslashreplace")
    try:
        return run(argv)
    except Refused as e:
        print(check.squash(str(e)))
        return 1
    except Usage as e:
        print("ledger.py: " + check.squash(str(e)), file=sys.stderr)
        return 2
    except OSError as e:
        print("ledger.py: cannot read or write: " + check.squash(str(e)), file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
