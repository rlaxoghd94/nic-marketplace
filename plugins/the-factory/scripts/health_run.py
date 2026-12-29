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
from health_checks import LINT_PLACES, LONG_LINES, MAX_BRANCHES
from health_map import (STR as MAP_STR, TABLES as MAP_TABLES, Map, candidates as map_candidates, folder_summary,
                        one_line, parse_map, render_map)
from health_units import by_number, rings

BATCH = 6  # tasks handed out at a time
MAX_READS = 3  # of one unit in a check
MAX_CONTINUE = 2  # more tries for the files that a first read left
COST_PER_READ = (0.3, 0.8)  # dollars, a guess from low to high
DEEP_ROLES = ("entry", "core", "adapter")  # read more than once
ROLE_ORDER = (*DEEP_ROLES, "support", "settings")
TASK_ORDER = ("map", "verify", "link", "unit")
MAX_CODE = 200  # characters of an evidence line in a brief; a minified file is one line
LANGUAGES = {"en": "English", "ko": "Korean"}  # what the texts in a work file are written in

SEVERITIES = ("P0", "P1", "P2")
KINDS = ("bug", "error-handling", "security", "test-gap", "maintenance")
ANSWERS = ("still", "resolved", "unchecked")
VERDICTS = ("confirmed", "refuted")
SUMMARY_PARTS = ("Provides", "Expects", "Uses")
FINDING_PARTS = ("severity", "file", "function", "kind", "title", "scenario", "fix")  # `evidence` follows them
# The tables of the work files. "Findings" is a table only in the single work file that health.py's parse_result reads.
RESULT_COLUMNS = {
    "Open items": ("id", "answer", "evidence"),
    "Findings": ("severity", "file", "function", "kind", "scenario", "fix"),
    "Suggestions": ("file", "function", "suggestion"),
}
VERDICT_COLUMNS = ("candidate", "verdict", "severity", "evidence")

EMPTY_STATE = {
    "version": 1, "map_commit": "", "setting_hashes": {}, "map_fixes": [], "files": {}, "units": {}, "tasks": {},
    "candidates": {}, "answers": {}, "refuted": [], "evidence_files": {}, "suggestions": [],
    "costs": {"map": 0.0, "unit": 0.0, "verify": 0.0, "link": 0.0}, "first": True,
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
        "bad_map": "the map cannot be read",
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
        "bad_map": "지도를 읽을 수 없습니다",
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


def result_parts(text):
    """The text under each of the four headings of the single work file that health.py's parse_result reads."""
    status = re.search(r"(?m)^STATUS:(.*)$", text)
    if not status or status[1].strip() != "DONE":
        raise ResultError("bad_status")
    return split_headings(text, (*RESULT_COLUMNS, "Not read"))[1]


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
    name = " ".join(name.split("(")[0].split())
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
        require(row, "answer", ANSWERS)
        if row["id"] in answers:
            raise ResultError("bad_id", row["id"])
        if row["answer"] == "resolved" and is_blank(row["evidence"]):
            raise ResultError("bad_evidence", row["id"])
        answers[row["id"]] = row["answer"], row["evidence"]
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
        name = row["candidate"]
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


def summary_key(summary):
    """Changes when what the unit provides or expects does; moved line numbers and `Uses` do not count."""
    kept = [[re.sub(r" @ (?:(?! @ ).)+:[0-9]+$", "", line) for line in summary[part]]
            for part in ("provides", "expects")]
    return hashlib.sha1(json.dumps(kept).encode()).hexdigest()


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


def new_task(kind, unit="", read=1, hashes=None, files=(), candidates=(), items=(), why=""):
    """An entry of `state["tasks"]`, not handed out yet. `hashes` are the files a `unit` task reads with their content
    hash of now, `files` the changed evidence files of a `link`. `candidates` are keys of `state["candidates"]`, `items`
    the ids of the open items that the task answers for or, in `verify`, judges. `why` tells the tasks of a kind apart:
    missing, stale or fixes for `map`; review, continued or again for `unit`; the changed summary lines for `link`.
    `replaced` is set on the reads of a unit when a map update has it read from the start again."""
    return {"kind": kind, "unit": unit, "read": read, "status": "pending", "files": list(hashes or files),
            "hashes": dict(hashes or {}), "candidates": list(candidates), "items": list(items), "why": why,
            "replaced": False}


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


def files_to_continue(ctx, unit):
    """path -> content hash of the files that the first read left, while there is a try left for them."""
    entry = ctx.state["units"][unit]
    firsts = [task["status"] for task in unit_tasks(ctx.state, unit).values() if task["read"] == 1]
    if not entry["pending"] or entry["continued"] >= MAX_CONTINUE or "done" not in firsts or "failed" in firsts:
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


def next_unit_task(ctx, unit, waiting):
    """(id, task) for the read that the unit needs now, or None."""
    state = ctx.state
    items = open_items(ctx, unit)
    if unit in waiting:
        ring = next((ring for ring in rings({name: set(entry["needs"]) for name, entry in state["units"].items()})
                     if unit in ring), {unit})
        if any(need in waiting and need not in ring for need in state["units"][unit]["needs"]):
            return None
        task = new_task("unit", unit, hashes=changed_files(ctx, unit), items=[i["id"] for i in items], why="review")
        first = "unit-%s-r1" % unit
        return (first if first not in state["tasks"] else free_id(state, first + "c")), task
    left = files_to_continue(ctx, unit)
    if left:
        answers = {name: answer["answer"] for name, answer in state["answers"].items()}
        items = [i["id"] for i in items if answers.get(i["id"], "unchecked") == "unchecked"]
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
            out[name] = new_task("verify", unit, state["tasks"].get(source, {}).get("read", 1),
                                 candidates=sorted(candidates, key=by_number), items=sorted(items, key=by_number))
    return out


def next_map_task(ctx, why):
    return {free_id(ctx.state, "map-"): new_task("map", why=why)}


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
    # have taken the unit away.
    out = {name: task for name, task in state["tasks"].items()
           if task["status"] == "pending" and task["unit"] in state["units"] and task["unit"] not in waiting}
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
        if fresh or not os.path.exists(task["brief"]):
            write_atomic(task["brief"], brief_text(ctx, task))
    if fresh:  # after the briefs: a task is out only when its brief is there
        store_state(ctx.folder, state)
    return tasks


def plan(ctx):
    """What is left of the check, for the question before the first one: units, reads and what the reads may cost."""
    state, left = ctx.state, []
    for unit, entry in state["units"].items():
        if is_waiting(ctx, unit):
            left.append(1 if entry["role"] not in DEEP_ROLES else MAX_READS - 1)
        elif later_read(state, unit) or any(task["status"] == "out" for task in unit_tasks(state, unit).values()):
            left.append(wanted_reads(state, unit) - entry["reads"])
    reads = sum(left)
    low, high = (round(reads * cost, 2) for cost in COST_PER_READ)
    return {"units": sum(1 for n in left if n), "reads": reads, "cost_low": low, "cost_high": high,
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


def close_check(ctx):
    """For the end of `save`, once the ledger is written: forgets the tasks of the check, so that the next one starts
    anew. A unit with a later read, a `verify` or a `link` that failed is marked as not reviewed. Returns those units.
    The files that a failed first read or continued read left have no hash of their content, so they need no mark."""
    state = ctx.state
    marked = sorted({task["unit"] for task in state["tasks"].values() if task["status"] == "failed"
                     and not task["replaced"] and (task["kind"] in ("verify", "link") or task["why"] == "again")
                     and task["unit"] in state["units"]}, key=by_number)
    for unit in marked:
        state["units"][unit]["reads"] = 0
        for path in unit_files(state, unit):
            state["files"][path]["hash"] = ""
    state.update(tasks={}, candidates={}, answers={})
    store_state(ctx.folder, state)
    return marked


# Briefs

def part(title, lines, intro=""):
    """A section of a brief, or nothing when it has no lines."""
    return ["", "## " + title] + ([intro, ""] if intro else []) + list(lines) if lines else []


def fenced(text):
    return ["````", *text.rstrip("\n").split("\n"), "````"]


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
    out += part("Files to read", bulleted(task["files"]), "Read every one of them in full.")
    out += part("Other files of this unit", bulleted(others), "Not part of this read. Open them when you need to.")
    out += part("Summaries of the units this one uses", needed_summaries(ctx, unit),
                "They say where to look. Confirm what they say in the code that is called.")
    out += part("Signals", signal_lines(ctx, unit), "A signal alone is not a finding.")
    if not first:
        return out
    out += part("Open items", item_lines(i for i in open_items(ctx, unit) if i["id"] in task["items"]),
                "Answer each one under `Open items`.")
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
    out += part("Changed files", bulleted(task["files"]), "The open items below have evidence in these files.")
    out += part("Files of this unit", bulleted(unit_files(ctx.state, unit)),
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
