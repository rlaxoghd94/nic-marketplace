"""`ledger.py migrate`: turn a topic of the old format into the one ledger.py keeps.

An old topic is a STATE.md written by hand (no `format:` line; a task is todo, running, done, blocked or retired) and
a LOG.md that may hold task rows moved out of it. What is written there becomes one `migrated` event and one `created`
event per task, in the column the task is in now. Moves made before the conversion are not known and not made up.

ledger.py calls run() with itself as `core`; its docstring lists what `core` offers. STATE.md is copied to STATE.v1.md
first. LOG.md and every other file stay as they are. When anything fails, the topic is left as it was.
"""
import contextlib
import os
import re

import check

STATES = {"todo": "", "running": "running", "done": "done", "blocked": "problem", "retired": "retired"}
FIELDS = ("scale", "attempt", "fix-round", "panes", "next")
REPO_COLUMNS = ("repo", "branch", "base", "approved-tree")
COPY = "STATE.v1.md"


def value(text):
    return "" if check.blank(text) else text


def log_rows(text):
    """Task rows moved to LOG.md, {id: row}: the lines the dashboard's log_task_rows takes. A later row wins."""
    rows = {}
    for line in text.splitlines():
        cells = check.cells(line) if line.lstrip().startswith("|") else []
        if len(cells) == len(check.TASK_COLUMNS) and cells[8].lower() in STATES and not check.blank(cells[0]):
            rows[cells[0].strip("`")] = dict(zip(check.TASK_COLUMNS, cells))
    return rows


def state_rows(core, text):
    """Rows of STATE.md's Tasks table, {id: row}. One that cannot be read is refused: skipping it would lose a task."""
    found = check.table(text, check.TASK_COLUMNS[:3])
    if found is None:
        core.refuse("STATE.md has no `| id | repo | reqs | ... |` Tasks table")
    rows = {}
    for cells in found:
        if check.blank(cells[0]):
            continue
        card = cells[0].strip("`")
        if len(cells) != len(check.TASK_COLUMNS):
            core.refuse("%s: the row has %d cells, not the %d of the Tasks table"
                        % (card, len(cells), len(check.TASK_COLUMNS)))
        if cells[8].lower() not in STATES:
            core.refuse("%s: unknown status %s; one of %s" % (card, cells[8] or "(empty)", ", ".join(STATES)))
        if card in rows:
            core.refuse("%s has two rows" % card)
        rows[card] = dict(zip(check.TASK_COLUMNS, cells))
    return rows


def header(core, text):
    """(phase, the other header lines, Repos rows) of an old STATE.md, as they are written there."""
    top = re.split(r"^## ", text, maxsplit=1, flags=re.M)[0]
    phase = check.kv(top, "phase")
    if check.blank(phase):
        core.refuse("STATE.md has no phase: line")
    repos = check.table(text, REPO_COLUMNS[:2])
    if repos is None:
        core.refuse("STATE.md has no `| repo | branch | ... |` Repos table")
    padding = [""] * len(REPO_COLUMNS)
    return (phase, {key: check.kv(top, key) or "" for key in FIELDS},
            [dict(zip(REPO_COLUMNS, r + padding)) for r in repos if not check.blank(r[0])])


def convert(core, view, state, log):
    """Add the events of the conversion to an empty view."""
    text = check.strip_comments(state)
    phase, fields, repos = header(core, text)
    here = state_rows(core, text)
    rows = {card: row for card, row in log_rows(log).items() if card not in here}
    rows.update(here)

    # `ready` or `waiting` is the ledger's own rule, asked with every card in place: a predecessor may come later in
    # the table. Another answer here would make the ledger add a `ready` event of its own.
    board = core.View(view.topic, [])
    board.cards = {card: {"state": STATES[row["status"].lower()] or "waiting", "replaced_by": []}
                   for card, row in rows.items()}

    view.phase = phase
    view.add("migrated", to=phase, actor="migrate", from_format=1, to_format=int(core.FORMAT), phase=phase,
             repos=repos, **fields)
    for card, row in rows.items():
        status, after = row["status"].lower(), check.items(row["after"])
        parallel = value(row["parallel"]).lower() or "no"
        if parallel not in ("yes", "no"):
            core.refuse("%s: parallel is %s, not yes or no" % (card, parallel))
        unmerged = status == "done" and row["merged"].lower() != "yes"
        view.add("created", card, STATES[status] or board.column(after, card), actor="migrate",
                 reason="병합 기록 없음" if unmerged else "", kind="task", role=value(row["agent"]), title="",
                 repo=value(row["repo"]), reqs=check.items(row["reqs"]), owns=value(row["owns"]), after=after,
                 parallel=parallel, model=value(row["model/effort"]), origin=[])


def run(core, home, topic):
    folder = core.topic_dir(home, topic)
    state, events, copy = (os.path.join(folder, name) for name in ("STATE.md", "events.jsonl", COPY))
    made = []  # files that were not there before, to take away again when the conversion fails

    def decide(view):
        found = core.format_of(home, topic)
        if found == core.FORMAT:
            return
        if found != "1":
            core.refuse_format(topic, found)
        if os.path.exists(events):
            core.refuse("%s has an events.jsonl but a STATE.md of the old format: an interrupted conversion? "
                        "Move events.jsonl away and run `migrate` again" % topic)
        with open(state, "rb") as f:
            original = f.read()
        convert(core, view, original.decode("utf-8", "replace"), check.read(os.path.join(folder, "LOG.md")) or "")
        if os.path.exists(copy):
            with open(copy, "rb") as f:
                if f.read() != original:
                    core.refuse("%s already has a %s that differs from STATE.md; move it away first" % (topic, COPY))
        else:
            made.append(copy)
            with open(copy, "xb") as f:
                f.write(original)
        # events last: while it is there, a second `migrate` stays out.
        made.extend((state + ".tmp", events))

    try:
        view = core.record(home, topic, decide)
    except BaseException:
        # record() appends the events before it replaces STATE.md. While STATE.md is still the old one, no other
        # command writes to this topic.
        if made and core.format_of(home, topic) == "1":
            for path in made:
                with contextlib.suppress(FileNotFoundError):
                    os.remove(path)
        raise
    if view.new:
        print("%s: 새 형식으로 변환함. 작업 카드 %d개, 원본은 %s" % (topic, len(view.cards), COPY))
    else:
        print("%s: 이미 새 형식임" % topic)
    return 0
