"""One run of check-health: its state between commands, `state.json`, the tasks that can be done next and their briefs,
and the work files its agents write for the four kinds of task (`map`, `unit`, `verify`, `link`). A work file that
breaks its format is refused whole, with the text at fault. Standard library only.
"""
import copy
import dataclasses
import datetime
import hashlib
import json
import os
import re
from dataclasses import dataclass, field

from health_base import HealthError, ResultError, file_hash, pipe_rows, read_lines, repo_path, write_atomic
from health_checks import LINT_PLACES, LONG_LINES, MAX_BRANCHES, MAX_CODE, qualified
from health_map import (STR as MAP_STR, TABLES as MAP_TABLES, Map, assign, candidates as map_candidates,
                        changed_settings, folder_summary, merge_update, one_line, owners, parse_map, problems,
                        render_map, row_names, stale)
from health_units import by_number, file_edges, levels, regrouped, rings, split, unit_edges, unit_roles

BATCH = 6  # tasks handed out at a time
MAX_READS = 3  # of one unit in a check
MAX_CONTINUE = 2  # more tries for the files that a first read left
COST_PER_RUN = (0.3, 0.8)  # dollars for one agent, a guess from low to high
DEEP_ROLES = ("entry", "core", "adapter")  # read more than once
ROLE_ORDER = (*DEEP_ROLES, "support", "settings")
TASK_ORDER = ("map", "verify", "link", "unit")
MAX_SUGGESTIONS = 3  # kept for a unit
LANGUAGES = {"en": "English", "ko": "Korean"}  # what the texts in a work file are written in

SEVERITIES = ("P0", "P1", "P2")
KINDS = ("bug", "error-handling", "security", "test-gap", "maintenance")
ANSWERS = ("still", "resolved", "unchecked")
VERDICTS = ("confirmed", "refuted")
SUMMARY_PARTS = ("Provides", "Expects", "Uses")
FINDING_PARTS = ("severity", "file", "function", "kind", "title", "scenario", "fix")  # `evidence` follows them
# The tables of the work files.
RESULT_COLUMNS = {
    "Open items": ("id", "answer", "evidence"),
    "Suggestions": ("file", "function", "suggestion"),
}
VERDICT_COLUMNS = ("candidate", "verdict", "severity", "evidence")

EMPTY_STATE = {
    "version": 1, "map_commit": "", "setting_hashes": {}, "map_fixes": [], "map_left": [], "files": {},
    "units": {}, "tasks": {}, "candidates": {}, "answers": {}, "refuted": [], "evidence_files": {}, "suggestions": [],
    "costs": {"map": 0.0, "unit": 0.0, "verify": 0.0, "link": 0.0},
    # Of health.py; `close_check` leaves them alone. The repository's name, whether the cost of some agent is unknown,
    # the last answer about each open item as {"answer", "key", "hash"}, `hash` being the content of the item's file
    # when it was last seen to be there, and what `save` still has to do once the ledger is written. An older state may
    # lack them.
    "name": "", "costs_partial": False, "last_answers": {}, "saved": {},
}

# The reasons of a ResultError by its `what`, and of an unreadable state.
STR = {
    "en": {
        "bad_state": "{path}: not a state file of this version of check-health",
        "bad_status": "the first line is not `STATUS: DONE` or `STATUS: PARTIAL`",
        "bad_heading": "this heading must be there exactly once",
        "bad_title": "unknown heading",
        "bad_line_in": "cannot read this line",
        "bad_value": "value not allowed",
        "bad_id": "a second answer for one item",
        "bad_evidence": "resolved without evidence",
        "bad_verdict": "a verdict without a candidate, or a second one for the same candidate",
        "bad_finding": "a finding's heading must be `### F<number>`, each number once",
        "no_part": "a part of this finding is missing",
        "no_title": "finding without a title",
        "bad_scenario": "finding without a scenario",
        "no_evidence": "no evidence given",
        "bad_file": "no such file in the repository",
        "bad_place": "not `<path>:<line>` of a file and line in the repository",
        "bad_map": "the map cannot be used",
        "partial_map": "a map must be finished: `STATUS: DONE`",
        "bad_partial": "`STATUS: PARTIAL`, but no file under `Not read`",
        "no_work": "the work file is missing or is not UTF-8 text",
        "unknown_task": "no such task in this check",
        "not_out": "this task is not waiting for a result",
        "unknown_item": "an answer for an item that the brief did not ask about",
        "unknown_candidate": "a verdict on something that the brief did not ask about",
        "missing_verdict": "no verdict for this one",
        "not_own_file": "under `Not read`, but not a file of this task",
        "not_in_map": "a finding must be in a file of a review unit; tests and files not looked at are in none",
        "not_evidence": "this file cannot be evidence: git ignores it, it is not text, or its path is spelled wrong",
    },
    "ko": {
        "bad_state": "{path}: 이 버전의 check-health가 쓴 상태 파일이 아닙니다",
        "bad_status": "첫 줄이 `STATUS: DONE`이나 `STATUS: PARTIAL`이 아닙니다",
        "bad_heading": "이 제목이 정확히 한 번 있어야 합니다",
        "bad_title": "모르는 제목입니다",
        "bad_line_in": "이 줄을 읽을 수 없습니다",
        "bad_value": "정해진 값이 아닙니다",
        "bad_id": "같은 항목에 대한 두 번째 답입니다",
        "bad_evidence": "근거 없이 resolved로 답했습니다",
        "bad_verdict": "후보가 없는 판정이거나 같은 후보에 대한 두 번째 판정입니다",
        "bad_finding": "지적의 제목은 `### F<번호>`이고 번호가 겹치지 않아야 합니다",
        "no_part": "이 지적에 빠진 항목이 있습니다",
        "no_title": "지적의 제목이 비어 있습니다",
        "bad_scenario": "문제가 되는 상황이 비어 있습니다",
        "no_evidence": "근거가 없습니다",
        "bad_file": "저장소에 없는 파일입니다",
        "bad_place": "저장소에 있는 파일과 줄을 가리키는 `<경로>:<줄>`이 아닙니다",
        "bad_map": "지도를 쓸 수 없습니다",
        "partial_map": "지도는 끝까지 써야 합니다: `STATUS: DONE`",
        "bad_partial": "`STATUS: PARTIAL`인데 `Not read`에 파일이 없습니다",
        "no_work": "작업 파일이 없거나 UTF-8 글이 아닙니다",
        "unknown_task": "이번 점검에 없는 작업입니다",
        "not_out": "결과를 기다리는 작업이 아닙니다",
        "unknown_item": "브리프가 묻지 않은 항목에 대한 답입니다",
        "unknown_candidate": "브리프가 묻지 않은 것에 대한 판정입니다",
        "missing_verdict": "판정이 빠졌습니다",
        "not_own_file": "`Not read`에 있지만 이 작업의 파일이 아닙니다",
        "not_in_map": "지적은 검토 묶음에 든 파일이어야 합니다. 테스트와 보지 않는 파일은 묶음에 없습니다",
        "not_evidence": "근거로 쓸 수 없는 파일입니다. git이 무시하거나, 글이 아니거나, 경로의 철자가 다릅니다",
    },
}


# The state

def state_path(folder):
    return os.path.join(folder, "state.json")


def load_state(folder, lang="en"):
    """The state kept in `folder`; an empty one when there is none yet."""
    path = state_path(folder)
    try:
        with open(path, encoding="utf-8") as f:
            state = json.load(f)
    except FileNotFoundError:
        return copy.deepcopy(EMPTY_STATE)
    except ValueError:  # not JSON, or not UTF-8
        state = None
    if not isinstance(state, dict) or state.get("version") != EMPTY_STATE["version"]:
        raise HealthError(STR[lang]["bad_state"].format(path=path))
    return state


def store_state(folder, state):
    os.makedirs(folder, exist_ok=True)
    write_atomic(state_path(folder), json.dumps(state, ensure_ascii=False, indent=1, sort_keys=True) + "\n")


# The parts of a work file

def split_headings(text, titles, mark="##"):
    """The text before the first heading, and the text under each of `titles`, which must all be there once."""
    pieces = re.split(r"(?m)^%s +(.*?)[ \t\r]*$" % mark, text)
    found = pieces[1::2]
    for title in titles:
        if found.count(title) != 1:
            raise ResultError("bad_heading", "%s %s" % (mark, title))
    for title in found:
        if title not in titles:
            raise ResultError("bad_title", "%s %s" % (mark, title))
    return pieces[0], dict(zip(found, pieces[2::2]))


def read_status(text):
    """The status in the first line, and the text with that line emptied so that line numbers stay."""
    found = re.match(r"\s*STATUS:[ \t]*(DONE|PARTIAL)[ \t\r]*(?:\n|\Z)", text)
    if not found:
        raise ResultError("bad_status")
    return found[1], "\n" * found[0].count("\n") + text[found.end():]


def work_parts(text, titles):
    """The status and the text under each heading. Text outside the headings is refused."""
    status, rest = read_status(text)
    before, parts = split_headings(rest, titles)
    refuse_text(before)
    return status, parts


def is_blank(text):
    """Whether a value is missing or a word that stands for nothing."""
    return text.lower().rstrip(".") in ("", "-", "–", "—", "none", "n/a", "없음")


def result_lines(body):
    """The lines that say something: not the blank ones, nor a "none" that fills an empty section."""
    lines = [line.strip() for line in body.split("\n")]
    return [line for line in lines if not is_blank(re.sub(r"^- ", "", line))]


def refuse_text(body):
    for line in result_lines(body):
        raise ResultError("bad_line_in", line)


def result_rows(parts, title, columns=None):
    """The rows of one table as dicts. A line that is no row of it is refused, so that nothing is lost unseen."""
    columns, rows = columns or RESULT_COLUMNS[title], []
    for line in result_lines(parts[title]):
        if not line.startswith("|"):
            raise ResultError("bad_line_in", line)
        for cells in pipe_rows(line):
            if tuple(c.lower() for c in cells) == columns:
                continue
            if len(cells) != len(columns):
                raise ResultError("bad_line_in", line)
            rows.append(dict(zip(columns, cells)))
    return rows


def bullets(body):
    """The text of every `- ` line. Any other line is refused."""
    out = []
    for line in body.split("\n"):
        line = line.rstrip()
        if is_blank(re.sub(r"^- +", "", line)):
            continue
        if not line.startswith("- "):
            raise ResultError("bad_line_in", line)
        out.append(line[2:].strip())
    return out


def require(row, key, allowed):
    if row[key] not in allowed:
        raise ResultError("bad_value", "%s: %s" % (key, row[key]))


def function_name(text):
    """One spelling for the ways to write a function: its bare name, "-" for code outside a function."""
    name = re.sub(r"^\s*(?:(?:async|def|function|func)\s+)*", "", text.replace("`", ""))
    name = re.sub(r"^\([^()]*\)", "", name)  # a Go receiver
    name = " ".join(name.split("(")[0].split()).replace(".<locals>", "")
    outside = is_blank(name) or name.lower() in ("<module>", "module", "module level", "module-level")
    return "-" if outside else name


# Findings

def inner_path(top, printed):
    """`printed`, written from the top of the repository, in its plain spelling; None when it is no file in it."""
    return None if os.path.isabs(printed) else repo_path(top, printed)


def read_place(top, printed):
    """The evidence at `<path>:<line>`, its code taken from the file and not from the agent."""
    found = re.fullmatch(r"(.+):([1-9][0-9]{0,8})", printed)
    path = found and inner_path(top, found[1])
    lines = read_lines(top, path) if path else []
    if not path or int(found[2]) > len(lines):
        raise ResultError("bad_place", printed)
    number = int(found[2])
    return {"path": path, "line": number, "code": lines[number - 1].decode("utf-8", "replace").strip(), "note": ""}


def finding_parts(name, block, top):
    """The values of one finding by key, and its evidence."""
    values, evidence = {}, None
    for line in block.split("\n"):
        line = line.rstrip()
        if not line:
            continue
        key, colon, value = line.partition(":")
        if evidence is None and line == "evidence:":
            evidence = []
        elif evidence is None and colon and key in FINDING_PARTS and key not in values:
            values[key] = value.strip()
        elif evidence is not None and line.startswith("- "):
            evidence.append(read_place(top, line[2:].strip()))
        elif evidence and not evidence[-1]["note"] and re.match(r"\s+- +\S", line):
            evidence[-1]["note"] = line.strip()[2:].strip()
        else:
            raise ResultError("bad_line_in", line)
    for key in FINDING_PARTS:
        if key not in values:
            raise ResultError("no_part", "%s: %s" % (name, key))
    if evidence is None:
        raise ResultError("no_part", name + ": evidence")
    return values, evidence


def parse_finding(name, block, top):
    values, evidence = finding_parts(name, block, top)
    require(values, "severity", SEVERITIES)
    require(values, "kind", KINDS)
    path = inner_path(top, values["file"])
    if not path:
        raise ResultError("bad_file", values["file"])
    if is_blank(values["title"]):
        raise ResultError("no_title", name)
    if is_blank(values["scenario"]):
        raise ResultError("bad_scenario", name)
    if not evidence:
        raise ResultError("no_evidence", name)
    return {"id": name, "severity": values["severity"], "path": path, "function": function_name(values["function"]),
            "kind": values["kind"], "title": values["title"], "scenario": values["scenario"],
            "fix": "" if is_blank(values["fix"]) else values["fix"], "evidence": evidence}


def parse_findings(body, top):
    before, *pieces = re.split(r"(?m)^### +(.*?)[ \t\r]*$", body)
    refuse_text(before)
    names = pieces[::2]
    for index, name in enumerate(names):
        if not re.fullmatch(r"F[0-9]+", name) or name in names[:index]:
            raise ResultError("bad_finding", "### " + name)
    return [parse_finding(name, block, top) for name, block in zip(names, pieces[1::2])]


# The work files

def parse_answers(parts):
    answers = {}
    for row in result_rows(parts, "Open items"):
        name = row["id"].strip("`")
        require(row, "answer", ANSWERS)
        if name in answers:
            raise ResultError("bad_id", name)
        if row["answer"] == "resolved" and is_blank(row["evidence"]):
            raise ResultError("bad_evidence", name)
        answers[name] = row["answer"], row["evidence"]
    return answers


def parse_summary(body):
    before, parts = split_headings(body, SUMMARY_PARTS, "###")
    refuse_text(before)
    return {title.lower(): bullets(parts[title]) for title in SUMMARY_PARTS}


def parse_unit(text, top, first=True):
    """The work file of a `unit` task. A later read (`first=False`) has no summary, here None, and no answers.
    `not_read` and the paths of `suggestions` are as the agent wrote them, not checked against the repository."""
    titles = ("Findings", "Suggestions", "Map", "Not read")
    status, parts = work_parts(text, ("Summary", "Open items", *titles) if first else titles)
    return {"status": status,
            "summary": parse_summary(parts["Summary"]) if first else None,
            "answers": parse_answers(parts) if first else {},
            "findings": parse_findings(parts["Findings"], top),
            "suggestions": [{"path": row["file"].strip("`"), "function": function_name(row["function"]),
                             "suggestion": row["suggestion"]} for row in result_rows(parts, "Suggestions")],
            "map": bullets(parts["Map"]),
            "not_read": bullets(parts["Not read"])}


def parse_link(text, top):
    """The work file of a `link` task."""
    status, parts = work_parts(text, ("Open items", "Findings", "Not read"))
    return {"status": status, "answers": parse_answers(parts), "findings": parse_findings(parts["Findings"], top),
            "not_read": bullets(parts["Not read"])}


def parse_verify(text):
    """The work file of a `verify` task: candidate id -> verdict, severity and evidence. The severity is "" where the
    file has `-`: a refuted candidate, or an answer about an open item (`H<n>`), which keeps its own."""
    _, parts = work_parts(text, ("Verdicts",))
    verdicts = {}
    for row in result_rows(parts, "Verdicts", VERDICT_COLUMNS):
        name = row["candidate"].strip("`")
        if is_blank(name) or name in verdicts:
            raise ResultError("bad_verdict", name)
        require(row, "verdict", VERDICTS)
        needs_severity = row["verdict"] == "confirmed" and not re.fullmatch(r"H[0-9]+", name)
        require(row, "severity", SEVERITIES if needs_severity else (*SEVERITIES, "-"))
        if is_blank(row["evidence"]):
            raise ResultError("no_evidence", name)
        verdicts[name] = {"verdict": row["verdict"], "severity": row["severity"].strip("-"),
                          "evidence": row["evidence"]}
    return verdicts


def parse_map_work(text):
    """The Map in the work file of a `map` task, all of its English headings there."""
    _, rest = read_status(text)
    split_headings(rest, [MAP_STR["en"][part] for part in ("purpose", *MAP_TABLES, "fixes")])
    try:
        return parse_map(rest)
    except HealthError as e:
        raise ResultError("bad_map", str(e))


# Summaries

def summary_text(summary):
    """The text of a unit's summary file, the same as under `## Summary` in the work file."""
    return "".join("### %s\n%s" % (title, "".join("- %s\n" % line for line in summary[title.lower()]))
                   for title in SUMMARY_PARTS)


def without_place(line):
    return re.sub(r" @ (?:(?! @ ).)+:[0-9]+$", "", line)


def summary_key(summary):
    """Changes when what the unit provides or expects does; moved line numbers and `Uses` do not count."""
    kept = [[without_place(line) for line in summary[part]] for part in ("provides", "expects")]
    return hashlib.sha1(json.dumps(kept).encode()).hexdigest()


def line_name(line):
    """What a summary line is about: the names in backticks that it starts with."""
    found = re.match(r"(?:`[^`]+`\s*)+", line)
    return " ".join(found[0].split()) if found else without_place(line)


def merge_summary(old, new):
    """`old` with the lines of `new` in place of those about the same thing, and the others of `new` added."""
    out = {}
    for title, lines in old.items():
        fresh = {}
        for line in new[title]:
            fresh.setdefault(line_name(line), []).append(line)
        names = set(fresh)
        out[title] = []
        for line in lines:
            out[title] += fresh.pop(line_name(line), []) if line_name(line) in names else [line]
        out[title] += [line for rest in fresh.values() for line in rest]
    return out


def summary_changes(unit, old, new):
    """The lines that differ in what a unit provides and expects, as a `link` brief shows them; all lines of `new` when
    `old` is None or does not show the difference."""
    old = old or {"provides": [], "expects": []}
    out = []
    for title in ("Provides", "Expects"):
        was, now = ([without_place(line) for line in summary[title.lower()]] for summary in (old, new))
        out += ["%s, %s, was: %s" % (unit, title, line) for line in was if line not in now]
        out += ["%s, %s, now: %s" % (unit, title, line) for line in now if line not in was]
    return out or (summary_changes(unit, None, new) if any(old.values()) else [])


# The tasks of a check

@dataclass
class Ctx:
    """One check of one repository. `section` is its part of the ledger, of which only `open` and `ignored` are read;
    `checks` has the lint result under `lint` (None when it did not run) and the long functions under `long`."""
    top: str
    name: str
    lang: str
    folder: str  # what is kept between checks: map.md, state.json, units/
    work: str  # briefs and work files
    state: dict
    map: "Map | None"
    section: object
    head: str
    checks: dict = field(default_factory=dict)
    stale: list = field(default_factory=list)  # why the map must be updated


def new_task(kind, unit="", read=1, hashes=None, files=(), candidates=(), items=(), why="", source=""):
    """An entry of `state["tasks"]`, not handed out yet. `hashes` are files with their content hash of now: those a
    `unit` task reads, those of a `verify`'s candidates, all that a `map` must place. `files` are the changed evidence
    files of a `link`; for a `unit` task they follow from `hashes`. `source`
    is the task whose result a `verify` judges. `candidates` are keys of `state["candidates"]`, `items`
    the ids of the open items that the task answers for or, in `verify`, judges. `why` tells the tasks of a kind apart:
    missing, stale or fixes for `map`; review, continued or again for `unit`; the changed summary lines for `link`.
    `replaced` is set on the reads of a unit when a map update has it read from the start again.
    `blind`, in the first read of a unit in a ring: the units it uses whose summaries were still to come.
    `take` adds `map_lines` (what a read after the last map update says of the map) and, in a later read and a `link`,
    `not_read`."""
    return {"kind": kind, "unit": unit, "read": read, "status": "pending",
            "files": list(hashes or ()) if kind == "unit" else list(files),
            "hashes": dict(hashes or {}), "candidates": list(candidates), "items": list(items), "why": why,
            "source": source, "replaced": False, "blind": []}


def free_id(state, stem, number=1):
    while stem + str(number) in state["tasks"]:
        number += 1
    return stem + str(number)


def add_link(state, unit, changes=(), files=()):
    """Has the next `next_tasks` hand out a `link` task for `unit`, because of the changed summary lines `changes` or
    the changed evidence files `files`. Returns its id."""
    name = free_id(state, "link-%s-" % unit)
    state["tasks"][name] = new_task("link", unit, files=files, why="\n".join(changes))
    return name


def unit_files(state, unit):
    return sorted(path for path, entry in state["files"].items() if entry["unit"] == unit)


def hashes_now(ctx, paths):
    """path -> content hash of the files that are there."""
    found = {path: file_hash(os.path.join(ctx.top, path)) for path in paths}
    return {path: value for path, value in found.items() if value}


def changed_files(ctx, unit):
    """path -> content hash of now for the files of the unit whose content nobody has read."""
    files = ctx.state["files"]
    return {path: value for path, value in hashes_now(ctx, unit_files(ctx.state, unit)).items()
            if value != files[path]["hash"]}


def unit_tasks(state, unit):
    """id -> task for the reads of the unit that count in this check."""
    return {name: task for name, task in state["tasks"].items()
            if task["kind"] == "unit" and task["unit"] == unit and not task["replaced"]}


def first_read_over(state, unit):
    """Whether the unit's first read of this check is done or has failed. A map update that gives the unit other files
    sets `reads` to 0 and `failed` to False, and with that asks for one more."""
    firsts = [task for task in unit_tasks(state, unit).values() if task["read"] == 1 and task["why"] != "continued"]
    entry = state["units"][unit]
    return bool(firsts) and all(task["status"] != "out" for task in firsts) and bool(entry["reads"] or entry["failed"])


def is_waiting(ctx, unit):
    """Whether the unit needs a first read in this check that is not over yet."""
    return not first_read_over(ctx.state, unit) and bool(changed_files(ctx, unit))


def reads_once_more(state, unit):
    """Whether there is a try left for the files that the first read left."""
    firsts = [task["status"] for task in unit_tasks(state, unit).values() if task["read"] == 1]
    return state["units"][unit]["continued"] < MAX_CONTINUE and "done" in firsts and "failed" not in firsts


def files_to_continue(ctx, unit):
    """path -> content hash of the files that the first read left, while there is a try left for them."""
    entry = ctx.state["units"][unit]
    if not entry["pending"] or not reads_once_more(ctx.state, unit):
        return {}
    return {path: value for path, value in changed_files(ctx, unit).items() if path in entry["pending"]}


def wanted_reads(state, unit):
    """How many times the unit is read: once more than twice when the second read found something that was confirmed."""
    if state["units"][unit]["role"] not in DEEP_ROLES:
        return 1
    seconds = {name for name, task in unit_tasks(state, unit).items() if task["read"] == 2}
    more = any(c["task"] in seconds and c["verdict"] == "confirmed" for c in state["candidates"].values())
    return MAX_READS if more else MAX_READS - 1


def later_read(state, unit):
    """The number of the later read that is due, or 0. Only a unit read in this check is read again."""
    tasks = unit_tasks(state, unit).values()
    number = state["units"][unit]["reads"] + 1
    if all(task["status"] != "done" for task in tasks) or any(task["status"] == "failed" and task["read"] > 1
                                                              for task in tasks):
        return 0
    return number if 1 < number <= wanted_reads(state, unit) else 0


def open_items(ctx, unit):
    """The unit's open items that a reviewer found; the script judges the others itself."""
    files = ctx.state["files"]
    return [item for item in ctx.section.open
            if item["source"] == "review" and files.get(item["path"], {}).get("unit") == unit]


def item_key(item):
    """What makes two items of the ledger the same one. For those of `review`, see `match_key` of health.py as well."""
    if item["source"] != "review":
        return item["source"], item["path"], one_line(item["function"].replace("`", ""))
    return item["path"], function_name(item["function"]), item["kind"]


def is_settled(ctx, item):
    """Whether the item was seen to be there, and neither its file nor another one with evidence changed since."""
    before = ctx.state.get("last_answers", {}).get(item["id"], {})
    if before.get("answer") != "still" or before.get("key") != list(item_key(item)) or not before.get("hash"):
        return False
    seen = {**ctx.state["evidence_files"].get(item["id"], {}), item["path"]: before["hash"]}
    return all((file_hash(os.path.join(ctx.top, path)) or "") == content for path, content in seen.items())


def items_to_ask(ctx, unit, files):
    """The open items that a first read of `files` answers for. One that is settled and has no evidence in these files
    is left out: the agent has nothing to look at, and its answer could only be a guess."""
    def is_read(item):
        return item["path"] in files or any(e["path"] in files for e in item["evidence"])

    return [item for item in open_items(ctx, unit) if is_read(item) or not is_settled(ctx, item)]


def next_unit_task(ctx, unit, waiting):
    """(id, task) for the read that the unit needs now, or None."""
    state = ctx.state
    if unit in waiting:
        ring = next((ring for ring in rings({name: set(entry["needs"]) for name, entry in state["units"].items()})
                     if unit in ring), {unit})
        if any(need in waiting and need not in ring for need in state["units"][unit]["needs"]):
            return None
        hashes = changed_files(ctx, unit)
        task = new_task("unit", unit, hashes=hashes, items=[i["id"] for i in items_to_ask(ctx, unit, hashes)],
                        why="review")
        first = "unit-%s-r1" % unit
        return (first if first not in state["tasks"] else free_id(state, first + "c")), task
    left = files_to_continue(ctx, unit)
    if left:
        answers = {name: answer["answer"] for name, answer in state["answers"].items()}
        items = [i["id"] for i in items_to_ask(ctx, unit, left) if answers.get(i["id"], "unchecked") == "unchecked"]
        return free_id(state, "unit-%s-r1c" % unit), new_task("unit", unit, hashes=left, items=items, why="continued")
    number = later_read(state, unit)
    if number:
        read = {path for task in unit_tasks(state, unit).values() for path in task["files"]}
        hashes = hashes_now(ctx, [path for path in unit_files(state, unit) if path in read])
        if hashes:
            return free_id(state, "unit-%s-r" % unit, number), new_task("unit", unit, number, hashes, why="again")
    return None


def next_verify_tasks(ctx):
    """id -> task for each read with candidates or `resolved` answers that nobody was asked to confirm yet."""
    state = ctx.state
    known = {item["id"] for item in ctx.section.open}
    found = {}  # id of the task they come from -> keys of candidates, ids of open items
    for key, candidate in state["candidates"].items():
        if candidate["verdict"] == "open":
            found.setdefault(candidate["task"], ([], []))[0].append(key)
    for name, answer in state["answers"].items():
        if answer["verdict"] == "open" and name in known:
            found.setdefault(answer["task"], ([], []))[1].append(name)
    out = {}
    for source, (candidates, items) in found.items():
        kind, _, rest = source.partition("-")
        unit, _, number = rest.rpartition("-")
        name = "verify-%s-%s" % (unit, "l" + number if kind == "link" else number)
        if name not in state["tasks"]:
            out[name] = new_task("verify", unit, state["tasks"].get(source, {}).get("read", 1), source=source,
                                 hashes=hashes_now(ctx, {state["candidates"][key]["path"] for key in candidates}),
                                 candidates=sorted(candidates, key=by_number), items=sorted(items, key=by_number))
    return out


def next_map_task(ctx, why):
    return {free_id(ctx.state, "map-"): new_task("map", hashes=hashes_now(ctx, map_candidates(ctx.top)), why=why)}


def ready_tasks(ctx):
    """id -> task for all that can be done now, when nothing is out."""
    state = ctx.state
    maps = [task for task in state["tasks"].values() if task["kind"] == "map"]
    if ctx.map is None or ctx.stale:
        if all(task["status"] != "failed" for task in maps):
            return next_map_task(ctx, "stale" if ctx.map else "missing")
        if ctx.map is None:
            return {}
    waiting = {unit for unit in state["units"] if is_waiting(ctx, unit)}
    # Only links are made before they are handed out. The first read of the unit comes before them; a map update can
    # have taken the unit away. A unit of which nothing was read, since its first read failed, has nothing to compare.
    known = {entry["unit"] for entry in state["files"].values() if entry["hash"]}
    out = {name: task for name, task in state["tasks"].items()
           if task["status"] == "pending" and task["unit"] in known and task["unit"] not in waiting}
    out.update(next_verify_tasks(ctx))
    out.update(filter(None, (next_unit_task(ctx, unit, waiting) for unit in state["units"])))
    if not out and state["map_fixes"] and all(task["why"] != "fixes" for task in maps):
        return next_map_task(ctx, "fixes")
    return out


def hand_out(ctx, name, task):
    """Notes in the state that the task is out."""
    state = ctx.state
    if task["why"] == "review":
        state["units"][task["unit"]].update(reads=0, continued=0, pending=[], failed=False)
        for old in unit_tasks(state, task["unit"]).values():
            old["replaced"] = True
        task["blind"] = [need for need in state["units"][task["unit"]]["needs"] if is_waiting(ctx, need)]
    elif task["why"] == "continued":
        state["units"][task["unit"]]["continued"] += 1
    if task["kind"] == "link":
        task["items"] = [item["id"] for item in open_items(ctx, task["unit"])]
    state["tasks"][name] = dict(task, status="out")


def listing(ctx, name):
    """What `next` says about a task."""
    task = ctx.state["tasks"][name]
    brief, work = (os.path.abspath(os.path.join(ctx.work, name + end)) for end in (".brief.md", ".md"))
    return {"id": name, "kind": task["kind"], "unit": task["unit"], "brief": brief, "work": work,
            "prompt": "Read your brief at %s and carry it out. Work file: %s" % (brief, work)}


def next_tasks(ctx):
    """The tasks to do now, at most BATCH, their briefs written; empty when the check is over. While tasks are out,
    these alone come again, so that a check that was cut off goes on."""
    state = ctx.state

    def order(name, task):
        role = state["units"].get(task["unit"], {}).get("role") if task["kind"] == "unit" else None
        return (TASK_ORDER.index(task["kind"]), ROLE_ORDER.index(role) if role in ROLE_ORDER else len(ROLE_ORDER),
                by_number(task["unit"]), by_number(name))

    out = {name: task for name, task in state["tasks"].items() if task["status"] == "out"}
    fresh = not out
    if fresh:
        ready = ready_tasks(ctx)
        out = {name: ready[name] for name in sorted(ready, key=lambda name: order(name, ready[name]))[:BATCH]}
        if not out:
            return []
        for name, task in out.items():
            hand_out(ctx, name, task)
    tasks = [listing(ctx, name) for name in sorted(out, key=lambda name: order(name, out[name]))]
    os.makedirs(ctx.work, exist_ok=True)
    for task in tasks:
        if fresh and os.path.exists(task["work"]):  # ids come again; an old file must not pass for the new result
            os.remove(task["work"])
        if fresh or not os.path.exists(task["brief"]):
            write_atomic(task["brief"], brief_text(ctx, task))
    if fresh:  # after the briefs: a task is out only when its brief is there
        store_state(ctx.folder, state)
    return tasks


def plan(ctx):
    """What is left of the check, for the question before the first one, all of it an estimate: the units, the reads
    that are sure to come, `runs`, about how many agents run at most, and what this costs, from the reads alone to all
    runs. The runs are the reads with a third one of every unit that can get one, a `verify` for each of them, a `link`
    for each unit that uses one that is read, and the update of the map."""
    state, left, most = ctx.state, {}, 0
    for unit, entry in state["units"].items():
        number = 0
        if is_waiting(ctx, unit):
            number, done = 1 if entry["role"] not in DEEP_ROLES else MAX_READS - 1, 0
        elif later_read(state, unit) or any(task["status"] == "out" for task in unit_tasks(state, unit).values()):
            number, done = wanted_reads(state, unit) - entry["reads"], entry["reads"]
        if number > 0:
            left[unit] = number
            most += MAX_READS - done if entry["role"] in DEEP_ROLES else number
    links = {task["unit"] for task in state["tasks"].values()
             if task["kind"] == "link" and task["status"] in ("pending", "out")}
    links.update(unit for unit, entry in state["units"].items() if not left.keys().isdisjoint(entry["needs"]))
    reads, runs = sum(left.values()), 2 * most + len(links) + bool(left)
    return {"units": len(left), "reads": reads, "runs": runs,
            "cost_low": round(reads * COST_PER_RUN[0], 2), "cost_high": round(runs * COST_PER_RUN[1], 2),
            "first": not (any(entry["hash"] for entry in state["files"].values())
                          or any(entry["summary_key"] for entry in state["units"].values()))}


def start_check(ctx):
    """For every `scan`: a map that failed is tried again. A check that was cut off keeps its other tasks."""
    tasks = ctx.state["tasks"]
    failed = [name for name, task in tasks.items() if task["kind"] == "map" and task["status"] == "failed"]
    for name in failed:
        del tasks[name]
    if failed:
        store_state(ctx.folder, ctx.state)


def files_left_by(state, kind):
    """unit -> the files that its later reads (`kind` is "unit") or its `link` tasks ("link") left."""
    out = {}
    for task in state["tasks"].values():
        left = [path for path in task.get("not_read", ()) if path in state["files"]]
        if task["kind"] == kind and left and not task["replaced"]:
            out.setdefault(task["unit"], set()).update(left)
    return out


def half_read(state):
    """The units whose second read left files."""
    return {task["unit"] for task in state["tasks"].values()
            if task["kind"] == "unit" and task["read"] == 2 and task.get("not_read") and not task["replaced"]}


def close_check(ctx):
    """For the end of `save`, once the ledger is written: forgets the tasks of the check, so that the next one starts
    anew. A unit with a later read, a `verify` or a `link` that failed is marked as not reviewed. Returns those units.
    The files that a failed first read or continued read left have no hash of their content, so they need no mark. The
    files that a `link` left are read in the next check. What was refuted and what was left out of the map is forgotten
    as well: both are about this check only."""
    state = ctx.state
    marked = sorted({task["unit"] for task in state["tasks"].values() if task["status"] == "failed"
                     and not task["replaced"] and (task["kind"] in ("verify", "link") or task["why"] == "again")
                     and task["unit"] in state["units"]}, key=by_number)
    for unit in marked:
        state["units"][unit]["reads"] = 0
        for path in unit_files(state, unit):
            state["files"][path]["hash"] = ""
    for path in set().union(*files_left_by(state, "link").values()):
        state["files"][path]["hash"] = ""
    for unit in half_read(state) & state["units"].keys():  # read twice only in part: it must not count later either
        state["units"][unit]["reads"] = min(state["units"][unit]["reads"], 1)
    state.update(tasks={}, candidates={}, answers={}, refuted=[], map_left=[])
    store_state(ctx.folder, state)
    return marked


# Taking results

def out_task(ctx, name):
    """The task `name`, which must be out."""
    task = ctx.state["tasks"].get(name)
    if task is None:
        raise ResultError("unknown_task", name)
    if task["status"] != "out":
        raise ResultError("not_out", "%s: %s" % (name, task["status"]))
    return task


def draft_of(ctx, name, status):
    """A copy of `ctx` to change, with the task in its new status. What goes wrong later leaves `ctx` as it was."""
    draft = dataclasses.replace(ctx, state=copy.deepcopy(ctx.state))
    draft.state["tasks"][name]["status"] = status
    return draft


def commit(ctx, draft):
    store_state(ctx.folder, draft.state)
    ctx.state, ctx.map, ctx.stale = draft.state, draft.map, draft.stale


def take(ctx, task_id, cost):
    """Checks the work file of a task that is out and moves what it says into the state. A file that breaks the format
    or names what is not there raises ResultError and changes nothing. `map.md` and the summaries are written before
    the state: a run cut off in between leaves the task out, and the same work file can be taken again."""
    kind = out_task(ctx, task_id)["kind"]
    try:
        with open(os.path.join(ctx.work, task_id + ".md"), encoding="utf-8") as f:
            text = f.read()
    except (FileNotFoundError, UnicodeDecodeError):
        raise ResultError("no_work")
    draft = draft_of(ctx, task_id, "done")
    takers = {"map": take_map, "unit": take_unit, "verify": take_verify, "link": take_link}
    texts = takers[kind](draft, task_id, text)  # path -> the new text, None for a file that nobody needs any more
    drop_known(draft)
    if cost is not None:
        draft.state["costs"][kind] += cost
    for path, content in texts.items():
        if content is not None:
            os.makedirs(os.path.dirname(path), exist_ok=True)
            write_atomic(path, content)
    commit(ctx, draft)
    for path, content in texts.items():
        if content is None and os.path.exists(path):
            os.remove(path)


def give_up(ctx, task_id, cost=None):
    """Notes that a task that is out has failed. Its candidates and answers stay open and reach no ledger."""
    kind = out_task(ctx, task_id)["kind"]
    draft = draft_of(ctx, task_id, "failed")
    task = draft.state["tasks"][task_id]
    if task["why"] == "review" and task["unit"] in draft.state["units"]:
        draft.state["units"][task["unit"]]["failed"] = True
        link_rings(draft)
    if cost is not None:
        draft.state["costs"][kind] += cost
    commit(ctx, draft)


def covered(ctx):
    """What the check looked at, from the state alone; call it before `close_check`. `failed` has the units whose first
    read failed, and `map`. `files_unread` are those that no first read finished; `later_unread` those that a later read
    left and `link_unread` those that a `link` left, which were read once."""
    state = ctx.state
    units = state["units"]
    done = {unit for unit, entry in units.items() if entry["reads"] and not entry["failed"] and not entry["pending"]}
    unread = {path for unit, entry in units.items() if not reads_once_more(state, unit) for path in entry["pending"]}
    later, link = (sorted(set().union(*files_left_by(state, kind).values())) for kind in ("unit", "link"))
    twice = {unit for unit in done if units[unit]["reads"] > 1} - half_read(state)
    failed = sorted((unit for unit, entry in units.items() if entry["failed"]), key=by_number)
    if any(task["kind"] == "map" and task["status"] == "failed" for task in state["tasks"].values()):
        failed.append("map")
    return {"units_done": len(done), "units_total": len(units),
            "units_twice": len(twice), "files_unread": sorted(unread), "later_unread": later, "link_unread": link,
            "refuted": sum(1 for c in state["candidates"].values() if c["verdict"] == "refuted"), "failed": failed}


# What a reviewer found

def place_key(entry):
    """What makes two findings the same."""
    return entry["path"], entry["function"], entry["kind"]


def files_left(work, own):
    """The files under `Not read`, each of which must be one of `own`."""
    paths = [line.strip("`") for line in work["not_read"]]
    for path in paths:
        if path not in own:
            raise ResultError("not_own_file", path)
    if work["status"] == "PARTIAL" and not paths:
        raise ResultError("bad_partial")
    return list(dict.fromkeys(paths))


def add_findings(ctx, name, findings):
    """Makes candidates of the findings of a task."""
    if not findings:
        return
    known = set(map_candidates(ctx.top))
    for found in findings:
        found = dict(found, function=qualified(ctx.top, found["path"], found["function"]))
        if found["path"] not in ctx.state["files"]:
            raise ResultError("not_in_map", found["path"])
        for at in found["evidence"]:
            if at["path"] not in known:
                raise ResultError("not_evidence", at["path"])
        ctx.state["candidates"]["%s/%s" % (name, found["id"])] = dict(found, task=name, verdict="open")


def add_answers(ctx, name, answers):
    """Notes the answers of a task. An item without one is `unchecked`. A unit's read, its `link` and the `verify` of an
    answer can be out together, so what is kept must not depend on which is taken first: any answer beats `unchecked`,
    `still` beats `resolved`, since closing an item wrongly hides it. Of two `resolved` the one that a `verify` was made
    for stays. Of two others the later task's, when there was a `verify`: that may have made the first one `still`. In
    all other cases that of the unit's read stays."""
    state, asked = ctx.state, ctx.state["tasks"][name]["items"]
    judged = {task["source"] for task in state["tasks"].values() if task["kind"] == "verify"}
    strength = {"unchecked": 0, "resolved": 1, "still": 2}
    for item in answers:
        if item not in asked:
            raise ResultError("unknown_item", item)
    for item in asked:
        answer, evidence = answers.get(item, ("unchecked", ""))
        before = state["answers"].get(item)
        if before:
            more = strength[answer] - strength[before["answer"]]
            by_unit, was_judged = before["task"] > name, before["task"] in judged  # "unit-..." sorts after "link-..."
            if more < 0 or more == 0 and (by_unit or was_judged if answer == "resolved" else
                                          by_unit and not was_judged):
                continue
        state["answers"][item] = {"answer": answer, "evidence": evidence, "task": name,
                                  "verdict": "open" if answer == "resolved" else "confirmed"}


def drop_known(ctx):
    """Removes the candidates of later reads that need no verdict: those confirmed in this check already, and those
    refuted in it for the same unit and content of the file. One that a `verify` was made for stays. It runs after every
    task, so the order in which a read and the `verify` of the read before it are taken does not matter. One that equals
    an open item stays too: `save` merges them."""
    state = ctx.state
    judged = {task["source"] for task in state["tasks"].values() if task["kind"] == "verify"}
    confirmed = {place_key(c) for c in state["candidates"].values() if c["verdict"] == "confirmed"}
    refuted = {tuple(entry) for entry in state["refuted"]}
    for key, candidate in list(state["candidates"].items()):
        source = state["tasks"].get(candidate["task"], {"read": 1})
        if candidate["verdict"] != "open" or candidate["task"] in judged or source["read"] == 1:
            continue
        place, path = place_key(candidate), candidate["path"]
        content = source["hashes"].get(path) or file_hash(os.path.join(ctx.top, path))
        if place in confirmed or (source["unit"], *place, content) in refuted:
            del state["candidates"][key]


# One kind of task each. They change the draft and return the files to write.

def take_unit(ctx, name, text):
    state, task = ctx.state, ctx.state["tasks"][name]
    unit, first = task["unit"], task["read"] == 1
    work = parse_unit(text, ctx.top, first)
    left = files_left(work, task["files"])
    for row in work["suggestions"]:
        if not inner_path(ctx.top, row["path"]):
            raise ResultError("bad_file", row["path"])
    add_answers(ctx, name, work["answers"])
    add_findings(ctx, name, work["findings"])
    for row in work["suggestions"]:
        row = dict(row, unit=unit)
        if row not in state["suggestions"] and sum(s["unit"] == unit for s in state["suggestions"]) < MAX_SUGGESTIONS:
            state["suggestions"].append(row)
    if any(t["why"] == "fixes" and t["status"] == "done" for t in state["tasks"].values() if t["kind"] == "map"):
        task["map_lines"] = work["map"]  # the map is updated once in a check
    else:
        state["map_fixes"] = list(dict.fromkeys(state["map_fixes"] + work["map"]))
    entry = state["units"].get(unit)
    if entry is None:  # its files went away while it was read
        return {}
    if not first:
        task["not_read"] = left
        if entry["reads"]:  # 0 when the unit is to be read from the start again
            entry["reads"] = task["read"]
        return {}
    for path in task["files"]:
        if path not in left and state["files"].get(path, {}).get("unit") == unit:
            state["files"][path]["hash"] = task["hashes"][path]
    entry["pending"] = left
    if task["why"] == "review":
        entry["reads"] = 1
    texts = take_summary(ctx, unit, work["summary"], task["why"] == "continued")
    link_rings(ctx, {unit: parse_summary(texts[summary_path(ctx, unit)])})
    return texts


def stored_summary(ctx, unit):
    """The unit's summary of the last read; None when there is none or it cannot be read."""
    try:
        with open(summary_path(ctx, unit), encoding="utf-8") as f:
            return parse_summary(f.read())
    except (FileNotFoundError, UnicodeDecodeError, ResultError):
        return None


def take_summary(ctx, unit, summary, continued):
    """Notes the summary. When it changed, or there was none, as after a first read that failed, the units that use this
    one and were reviewed without it are looked at again: those that nobody reads in this check, and those whose first
    read was handed out before. A unit in a ring that read without any summary of this one is left to `link_rings`."""
    state = ctx.state
    entry, old = state["units"][unit], stored_summary(ctx, unit)
    if continued and old:
        summary = merge_summary(old, summary)
    key = summary_key(summary)
    if key != entry["summary_key"]:
        entry["summary_key"] = key
        changes = summary_changes(unit, old, summary)
        for other, user in state["units"].items():
            if unit not in user["needs"] or not changes:
                continue
            reads = unit_tasks(state, other).values()
            if all(unit not in task["blind"] for task in reads) if reads else not is_waiting(ctx, other):
                add_link(state, other, changes=changes)
    return {summary_path(ctx, unit): summary_text(summary)}


def link_rings(ctx, fresh=None):
    """Units in a ring are read without each other's summaries. Once these are there, each of them gets a `link`.
    `fresh` has the summaries that are not written yet."""
    state = ctx.state
    for unit in state["units"]:
        for task in unit_tasks(state, unit).values():
            needs = [need for need in task["blind"] if need in state["units"]]
            if not needs or task["status"] == "out" or any(is_waiting(ctx, need) for need in needs):
                continue
            task["blind"] = []
            changes = []
            for need in needs:
                summary = (fresh or {}).get(need) or stored_summary(ctx, need)
                changes += summary_changes(need, None, summary) if summary else []
            if changes:
                add_link(state, unit, changes=changes)


def take_link(ctx, name, text):
    task = ctx.state["tasks"][name]
    work = parse_link(text, ctx.top)
    own = unit_files(ctx.state, task["unit"])
    left = files_left(work, {*own, *task["files"]})
    add_answers(ctx, name, work["answers"])
    add_findings(ctx, name, work["findings"])
    task["not_read"] = [path for path in left if path in own]
    return {}


def check_places(top, known, name, evidence, needed=True):
    """Refuses the evidence of a verdict that names a line which its file, one of `known`, does not have, or, when one
    is `needed`, no `<path>:<line>` at all."""
    named = False
    for path in known:
        if path + ":" not in evidence:
            continue
        for found in re.finditer(r"(?<![\w./-])(?:\./)?%s:([1-9][0-9]{0,8})(?![0-9])" % re.escape(path), evidence):
            named = True
            read_place(top, "%s:%s" % (path, found[1]))
    if needed and not named:
        raise ResultError("bad_place", "%s: %s" % (name, evidence))


def take_verify(ctx, name, text):
    state, task = ctx.state, ctx.state["tasks"][name]
    verdicts = parse_verify(text)
    asked = {state["candidates"][key]["id"]: key for key in task["candidates"]}
    for one in verdicts:
        if one not in asked and one not in task["items"]:
            raise ResultError("unknown_candidate", one)
    for one in (*asked, *task["items"]):
        if one not in verdicts:
            raise ResultError("missing_verdict", one)
    known = map_candidates(ctx.top)
    for one, row in verdicts.items():
        # an item that the agent did not get to stays open, with that as the evidence
        check_places(ctx.top, known, one, row["evidence"], one in asked or row["verdict"] == "confirmed")
    for one, key in asked.items():
        candidate, row = state["candidates"][key], verdicts[one]
        candidate["verdict"] = row["verdict"]
        if row["verdict"] == "confirmed":
            candidate["severity"] = row["severity"]
        elif candidate["path"] in task["hashes"]:
            entry = [task["unit"], *place_key(candidate), task["hashes"][candidate["path"]]]
            if entry not in state["refuted"]:
                state["refuted"].append(entry)
    for item in task["items"]:
        answer, row = state["answers"].get(item), verdicts[item]
        if not answer or answer["task"] != task["source"]:  # a `link` has answered since
            continue
        answer["verdict"] = "confirmed"
        if row["verdict"] == "refuted":
            answer.update(answer="still", evidence=row["evidence"])
    return {}


# The map

def is_named(name, text):
    """Whether `text` has `name` as a whole word or path. Only ASCII counts as more of a word: Korean particles follow a
    name without a space."""
    return name in text and re.search(r"(?<![\w./-])%s(?![\w/-]|\.\w)" % re.escape(name), text, re.ASCII) is not None


def named_rows(note, old, new, paths):
    """The names of the rows of both maps that `note` is about: those it names by area, path or place, and those of the
    files and folders it names."""
    parents = {path[:i + 1] for path in paths for i, letter in enumerate(path) if letter == "/"}
    folders = tuple(folder for folder in parents if is_named(folder, note) or is_named("`%s`" % folder[:-1], note)
                    or "/" in folder[:-1] and is_named(folder[:-1], note))
    named = rows_of([path for path in paths if path.startswith(folders) or is_named(path, note)], old, new)
    for m in (old, new):
        for table in MAP_TABLES:
            for row in getattr(m, table):
                names = row_names(table, row)
                if table == "entries":
                    names = names + [re.sub(r":[0-9].*$", "", row["where"]).strip("`")]
                if any(is_named(name, note) for name in names):
                    named.update(row_names(table, row))
    return named


def rows_of(files, *maps):
    """The names of the rows that `files` belong to."""
    return {name for m in maps for table, index in set(owners(m, files).values())
            for name in row_names(table, getattr(m, table)[index])}


def updated_map(ctx, new, paths, touched):
    """The current map with the `touched` rows of `new`. When these do not fit without others, such as the row for a
    file without one, the others are taken too."""
    placed = owners(new, paths)
    while True:
        merged = merge_update(ctx.map, new, touched)
        owned = owners(merged, paths)
        used, names = set(owned.values()), {row["name"] for row in merged.areas}
        more = {name for path in paths if path not in owned and path in placed
                for name in row_names(placed[path][0], getattr(new, placed[path][0])[placed[path][1]])}
        for table in ("areas", "settings"):
            for index, row in enumerate(getattr(merged, table)):
                if (table, index) not in used:
                    more.update(row_names(table, row))
        for row in merged.areas:
            missing = [need for need in row["needs"] if need not in names]
            more.update(missing, [row["name"]] if missing else [])
        if more <= touched:
            return merged
        touched |= more


def usable_map(m, paths, lang):
    for problem in problems(m, paths, lang):
        raise ResultError("bad_map", problem)
    return dataclasses.replace(m, fixes=[])


def rows_left(new, merged, lang):
    """What the agent wrote and the merge did not take, as text."""
    out = []
    if new.purpose != merged.purpose:
        out.append("%s: %s" % (MAP_STR[lang]["purpose"], one_line(" ".join(new.purpose))))
    for table in MAP_TABLES:
        out += ["%s: %s" % (MAP_STR[lang][table], " | ".join(
            ", ".join(cell) if isinstance(cell, list) else cell for cell in row.values()))
            for row in getattr(new, table) if row not in getattr(merged, table)]
    return out


def take_map(ctx, name, text):
    """`map_left` in the state gets what would be lost without a trace: notes that name no row, rows that the update was
    not about, and what the agent wrote under `To fix`."""
    state, task = ctx.state, ctx.state["tasks"][name]
    if read_status(text)[0] == "PARTIAL":
        raise ResultError("partial_map")
    old, paths = ctx.map, map_candidates(ctx.top)
    new = parse_map_work(text)
    own_fixes, notes = new.fixes, list(dict.fromkeys((old.fixes if old else []) + state["map_fixes"]))
    m = new = usable_map(new, paths, ctx.lang)
    unused, rows = notes, []
    if old:
        named = {note: named_rows(note, old, new, paths) for note in notes}
        touched = rows_of(changed_settings(old, paths, ctx.top, state["setting_hashes"]), old, new)
        m = usable_map(updated_map(ctx, new, paths, touched.union(*named.values())), paths, ctx.lang)
        unused, rows = [note for note in notes if not named[note]], rows_left(new, m, ctx.lang)
    left = [{"what": what, "text": line} for what, lines in (("note", unused), ("row", rows), ("to_fix", own_fixes))
            for line in lines]
    state["map_left"] += [entry for entry in left if entry not in state["map_left"]]
    # What the agent could read. A settings file that was edited since makes the map stale.
    seen = {path: task["hashes"].get(path, "") for path, (table, _) in assign(m, paths).items() if table == "settings"}
    task["hashes"] = {}  # one for every file of the repository, of no more use
    state.update(map_commit=m.commit, map_fixes=[], setting_hashes=seen)
    ctx.map, ctx.stale = m, stale(m, paths, ctx.top, seen)
    units = set(state["units"])
    place_files(ctx, paths)
    texts = {summary_path(ctx, unit): None for unit in units - set(state["units"])}
    return {os.path.join(ctx.folder, "map.md"): render_map(ctx.name, m, ctx.lang), **texts}


def place_files(ctx, paths):
    """Puts the files `paths` into units by the map, in the state: for a new map, and for a `scan`, since files come and
    go. Does not store the state. A unit that is new or was split again has nothing read: `hash` is "" for all of its
    files. A unit that got a file, or has one that is in another area than before, is due for a first read of those. The
    areas are kept in the state, so that a map that was written before a cut off does not hide what moved."""
    state = ctx.state
    sizes = {}
    for path in paths:
        try:
            sizes[path] = os.path.getsize(os.path.join(ctx.top, path))
        except OSError:  # gone since it was listed
            continue
    previous = {path: entry["unit"] for path, entry in state["files"].items()}
    mapping = split(ctx.map, sizes, previous)
    needs = unit_edges(ctx.map, mapping, file_edges(ctx.top, mapping))
    roles, level = unit_roles(ctx.map, mapping), levels(needs)
    again = regrouped(previous, mapping) | (set(mapping.values()) - set(previous.values()))
    areas = {path: name for path, (_, name) in assign(ctx.map, mapping).items()}
    files, due = {}, set(again)
    for path, unit in mapping.items():
        entry = state["files"].get(path, {})
        keep = previous.get(path) == unit and unit not in again and entry.get("area", areas[path]) == areas[path]
        files[path] = {"unit": unit, "area": areas[path], "hash": entry["hash"] if keep else ""}
        if not keep:
            due.add(unit)
    units = {}
    for unit in sorted(needs, key=by_number):
        entry = dict({"reads": 0, "continued": 0, "pending": [], "summary_key": "", "failed": False},
                     **state["units"].get(unit, {}))
        entry.update(role=roles[unit], needs=sorted(needs[unit], key=by_number), level=level[unit],
                     pending=[path for path in entry["pending"] if mapping.get(path) == unit])
        if unit in due:
            entry.update(reads=0, continued=0, pending=[], failed=False)
        units[unit] = entry
    state.update(files=files, units=units)


# Briefs

def part(title, lines, intro=""):
    """A section of a brief, or nothing when it has no lines."""
    return ["", "## " + title] + ([intro, ""] if intro else []) + list(lines) if lines else []


def fenced(text):
    return ["````", *text.rstrip("\n").split("\n"), "````"]


def listed(paths):
    """Paths as they are: a name can have two spaces in a row."""
    return ["- " + path for path in paths]


def bulleted(values):
    return ["- " + one_line(value) for value in values]


def place_of(entry):
    return entry["path"] if entry["function"] == "-" else "%s, `%s`" % (entry["path"], entry["function"])


def item_lines(items):
    out = []
    for item in items:
        out += ["- %s: %s (%s, %s)" % (item["id"], one_line(item["title"]), place_of(item), item["kind"]),
                "  - Problem: " + one_line(item["problem"])]
        if item["evidence"]:
            out.append("  - Seen at: " + ", ".join("%s:%s" % (e["path"], e["line"]) for e in item["evidence"]))
    return out


def summary_path(ctx, unit):
    return os.path.abspath(os.path.join(ctx.folder, "units", unit + ".md"))


def needed_summaries(ctx, unit):
    """The summaries of the units that this one uses. One that is about to change, as in a ring, is left out."""
    return ["- `%s`: %s" % (need, summary_path(ctx, need)) for need in ctx.state["units"][unit]["needs"]
            if os.path.exists(summary_path(ctx, need)) and not is_waiting(ctx, need)]


def signal_lines(ctx, unit):
    """The lint violations of the unit's files by rule, and its long functions."""
    files, rules = set(unit_files(ctx.state, unit)), {}
    for hit in (ctx.checks.get("lint") or {"hits": []})["hits"]:
        if hit["path"] in files:
            rules.setdefault(hit["rule"], []).append((hit["path"], hit["line"] or 1))
    out = ["- Lint `%s`: %d, at %s" % (rule, len(rules[rule]),
                                       ", ".join("%s:%d" % at for at in sorted(rules[rule])[:LINT_PLACES]))
           for rule in sorted(rules, key=lambda rule: (-len(rules[rule]), rule))]
    return out + ["- Long function `%s` at %s:%d (over %d lines or %d branches)" % (
        item["function"], item["path"], item["evidence"][0]["line"], LONG_LINES, MAX_BRANCHES)
        for item in ctx.checks.get("long") or [] if item["path"] in files]


def unit_brief(ctx, task):
    unit, first, continued = task["unit"], task["read"] == 1, task["why"] == "continued"
    others = [path for path in unit_files(ctx.state, unit) if path not in task["files"]]
    out = part("What this project does", ctx.map.purpose)
    out += part("Entry points", bulleted("%s: %s" % (row["where"], row["what"]) for row in ctx.map.entries))
    out += part("Files to read", listed(task["files"]), "Read every one of them in full.")
    out += part("Other files of this unit", listed(others), "Not part of this read. Open them when you need to.")
    out += part("Summaries of the units this one uses", needed_summaries(ctx, unit),
                "They say where to look. Confirm what they say in the code that is called.")
    out += part("Signals", signal_lines(ctx, unit), "A signal alone is not a finding.")
    if not first:
        return out
    out += part("Open items", item_lines(i for i in open_items(ctx, unit) if i["id"] in task["items"]),
                "Answer each one under `Open items`.")
    out += part("Other open items", item_lines(i for i in open_items(ctx, unit) if i["id"] not in task["items"]),
                "Not part of this read: do not answer them, and do not report them again.")
    ignored = [i for i in ctx.section.ignored
               if i["source"] == "review" and i["path"] in unit_files(ctx.state, unit)]
    out += part("Ignored", ["- %s, %s: %s" % (place_of(i), i["kind"], one_line(i["reason"])) for i in ignored],
                "Do not report these again.")
    try:
        with open(summary_path(ctx, unit), encoding="utf-8") as f:
            summary = f.read()
    except FileNotFoundError:
        return out
    if continued:
        return out + part("Summary so far", fenced(summary), "Another agent read the other files and wrote this. Write "
                          "only the lines that the files to read add or correct.")
    return out + part("Previous summary", fenced(summary), "From an earlier review of this unit. Write "
                      "the whole summary again. Copy word for word every line whose behaviour is the same; only the "
                      "place after ` @ ` may differ.")


def verify_brief(ctx, task):
    """Neither the reviewer's notes nor the fix: the agent that confirms must come to its own view."""
    out = []
    for key in task["candidates"]:
        c = ctx.state["candidates"][key]
        out += ["", "### " + c["id"], "- Place: " + place_of(c), "- Title: " + one_line(c["title"]),
                "- Scenario: " + one_line(c["scenario"]), "- Evidence:"]
        out += ["  - %s:%d: %s" % (e["path"], e["line"], e["code"][:MAX_CODE]) for e in c["evidence"]]
    out = part("Candidates", out[1:], "Try to show that the scenario cannot happen.")
    answers = []
    for item in ctx.section.open:
        if item["id"] in task["items"]:
            answers += ["", "### " + item["id"], "- Place: " + place_of(item), "- Title: " + one_line(item["title"]),
                        "- Problem: " + one_line(item["problem"]),
                        "- Said to show that it is resolved: " + one_line(ctx.state["answers"][item["id"]]["evidence"])]
    return out + part("Items said to be resolved", answers[1:], "`confirmed` means that the problem is gone, `refuted` "
                      "that it can still happen. The severity is `-`.")


def link_brief(ctx, task):
    unit = task["unit"]
    out = part("What changed", fenced(task["why"]) if task["why"] else [],
               "These lines in the summaries of units that this one uses:")
    out += part("Changed files", listed(task["files"]), "The open items below have evidence in these files.")
    out += part("Files of this unit", listed(unit_files(ctx.state, unit)),
                "Find where they use what changed, and check that they still fit it.")
    out += part("Summaries of the units this one uses", needed_summaries(ctx, unit))
    return out + part("Open items", item_lines(i for i in open_items(ctx, unit) if i["id"] in task["items"]),
                      "Answer each one under `Open items`.")


def size_text(size):
    return "%d KB" % round(size / 1024) if size >= 1024 else "%d B" % size


def map_brief(ctx, task):
    start = ["# " + ctx.name, "Base: commit %s, %s" % (ctx.head or "-", datetime.date.today().isoformat())]
    out = part("First lines of the map", fenced("\n".join(start)), "They follow the `STATUS` line.")
    if task["why"] == "missing":
        rows = ["| Folder | Files | Size by extension |", "| --- | --- | --- |"]
        for row in folder_summary(ctx.top, map_candidates(ctx.top)):
            sizes = sorted(row["bytes"].items(), key=lambda pair: (-pair[1], pair[0]))
            rows.append("| %s | %d | %s |" % (row["folder"].replace("|", "\\|"), row["files"], ", ".join(
                "%s %s" % (extension or "(none)", size_text(size)) for extension, size in sizes)))
        return out + part("Folders", rows, "Every file in them needs a row of the map. There is no map yet: write it.")
    out += part("Does not fit the map", bulleted(ctx.stale))
    out += part("To fix", bulleted(dict.fromkeys(ctx.map.fixes + ctx.state["map_fixes"])),
                "What reviewers saw that differs from the map.")
    return out + part("Current map", fenced(render_map(ctx.name, dataclasses.replace(ctx.map, fixes=[]), "en")),
                      "Write the whole map. Change or add only the rows that the parts above are about; copy the "
                      "others word for word.")


def brief_text(ctx, task):
    """The brief of a task that is in the state; `task` is what `next_tasks` returns for it."""
    entry = ctx.state["tasks"][task["id"]]
    kind, form = entry["kind"], entry["kind"]
    if kind == "unit":
        form = "first read" if entry["read"] == 1 else "later read"
        kind = "unit (%s)" % form
    out = ["Task: " + kind, "Repository: " + ctx.name]
    if entry["unit"]:
        out.append("Unit: " + entry["unit"])
    out += ["Repository root: %s (the paths of code files are relative to it)" % os.path.abspath(ctx.top),
            "Commit: " + (ctx.head or "-"), "Language: " + LANGUAGES[ctx.lang],
            "Work file: " + task["work"], "Work file format: " + form]
    parts = {"map": map_brief, "unit": unit_brief, "verify": verify_brief, "link": link_brief}
    return "\n".join(out + parts[entry["kind"]](ctx, entry)) + "\n"
