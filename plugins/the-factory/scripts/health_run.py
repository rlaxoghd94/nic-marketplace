"""One run of check-health: its state between commands, `state.json`, and the work files its agents write for the four
kinds of task (`map`, `unit`, `verify`, `link`). A work file that breaks its format is refused whole, with the text at
fault. Standard library only.
"""
import copy
import hashlib
import json
import os
import re

from health_base import HealthError, ResultError, pipe_rows, read_lines, repo_path, write_atomic
from health_map import STR as MAP_STR, TABLES as MAP_TABLES, parse_map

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
