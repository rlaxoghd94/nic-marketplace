#!/usr/bin/env python3
"""The codebase health check of /the-factory:check-health and its ledger, `<home>/.the-factory/HEALTH.md`.

    health.py scan <repo> [--lang en|ko] [--out <json>] [--brief <md>] [--work <work file path>]
    health.py save <repo> --scan <json> --work <work file> [--session <uuid>] [--lang en|ko]
    health.py ignore <repo> <ID> --reason <text> [--lang en|ko]

`scan` gathers the signals, lints, picks what to read and prints a summary. `--out` writes the whole result as JSON,
`--brief` the reviewer's brief, unless there is nothing to look at. It changes no file of the repository.
`save` checks the reviewer's result in the work file, merges it and the scan's JSON into the ledger as it is now, and
prints the report. A result that breaks the format changes nothing. `--session` is the reviewer's own session when it
ran in a rex pane; without it the cost is that of this session's newest health-reviewer that names the work file.
`ignore` moves an open item of the repository at <repo> to its ignored list. The ledger holds one `## <name>`
section per repository; only that section is rewritten. A ledger that cannot be read is left as it is.
The name is the one in PROJECT.md's Repos table, else the path of the main worktree from the home.
`--lang` is for messages when no factory home is found; otherwise PROJECT.md's `language` is used.
Standard library only. Exits 1 with a message on stderr when it could not do what was asked.
"""
import argparse
import ast
import collections
import json
import os
import re
import shlex
import shutil
import signal
import stat
import subprocess
import sys
import tempfile
import warnings
from dataclasses import dataclass, field
from datetime import date

import usage
from health_base import (HealthError, ResultError, file_hash, git, is_scratch, listed_files, nul_list, read_lines,
                         repo_path, write_atomic)

# Constants and strings

TOTAL_CAP = 150 * 1024  # bytes to read in one check
FILE_CAP = 50 * 1024  # bytes to read of one file
WHOLE_FILE = 40 * 1024  # a changed file up to this size is read whole
CONTEXT_LINES = 60
CHURN_DAYS = 30
MAX_SUGGESTIONS = 3
LINT_TIMEOUT = 120
TAIL_LINES = 20
FIXTURE_DIRS = {"fixtures", "mock"}
SKIPPED_DIRS = FIXTURE_DIRS | {"node_modules", ".the-factory"}
SKIPPED_SUFFIXES = (".md", ".txt", ".rst", ".svg", ".png", ".jpg", ".jpeg", ".gif", ".webp", ".ico", ".pdf", ".ttf",
                    ".woff", ".woff2", ".lock", ".min.js", ".min.css")
SKIPPED_NAMES = {"package-lock.json", "npm-shrinkwrap.json", "pnpm-lock.yaml", "go.sum", "gradle.lockfile"}
JS_SUFFIXES = (".js", ".jsx", ".mjs", ".cjs", ".ts", ".tsx", ".mts", ".cts")

SEVERITIES = ("P0", "P1", "P2")
SOURCES = ("review", "lint", "cycle", "complexity")
# table name -> the item keys of its columns, "location" being `path` and function together
COLUMNS = {
    "open": ("id", "severity", "title", "location", "kind", "source", "since", "checks"),
    "ignored": ("id", "location", "kind", "source", "reason"),
}
# The same tables as 1.6.0 wrote them.
OLD_COLUMNS = {
    "open": ("id", "severity", "location", "kind", "scenario", "since"),
    "ignored": ("id", "location", "kind", "reason"),
}
DETAILS = ("problem", "fix", "evidence", "rerun")  # the parts of an item's detail block, in their order

# What `save` needs of the JSON `scan` wrote.
SCAN_KEYS = {"top", "name", "head", "lint", "open", "ignored", "unread", "unread_before", "skipped", "excluded"}
KINDS = ("bug", "error-handling", "security", "test-gap", "maintenance")
ANSWERS = ("still", "resolved", "unchecked")
# The tables of the reviewer's work file, as agents/health-reviewer.md states them.
RESULT_COLUMNS = {
    "Open items": ("id", "answer", "evidence"),
    "Findings": ("severity", "file", "function", "kind", "scenario", "fix"),
    "Suggestions": ("file", "function", "suggestion"),
}

STR = {
    "en": {
        "open": "Open items",
        "ignored": "Ignored items",
        "unread": "Not read yet",
        "details": "Item details",
        "id": "ID",
        "severity": "Severity",
        "location": "Location",
        "kind": "Kind",
        "scenario": "When it goes wrong",
        "title": "Title",
        "source": "Found by",
        "since": "First seen",
        "checks": "Checks open",
        "reason": "Reason",
        "header": "Last check: {date}, commit {commit}, agent cost {cost}, next ID H{next_id}",
        "covered": "Coverage: everything read",
        "uncovered": "Coverage: {n} files not read",
        "problem": "Problem:",
        "fix": "Fix:",
        "evidence": "Evidence:",
        "evidence_part": "Evidence: {n} places, first {m}:",
        "rerun": "Rerun:",
        "bad_line": "{path}:{line}: cannot read this line; fix it by hand, nothing was written",
        "not_utf8": "{path}: not UTF-8; nothing was written",
        "bad_item": "{path}: this item could not be read back: {item}; nothing was written",
        "no_home": "No factory home found. Run /the-factory:init first.",
        "name_taken": "{top}: this repository has no row in the Repos table of PROJECT.md, and another repository "
                      "already has the name {name}. Add a row with a name of its own; nothing was written",
        "need_reason": "A reason is required.",
        "unknown_id": "{id} is not an open item of {name}.",
        "moved": "{id} moved to the ignored items of {name}.",
        "skip_refused": "Lint command not run: it would change files (--fix, --write)",
        "skip_not_run": "Linter could not be run",
        "skip_timeout": "Linter took too long and was stopped",
        "skip_no_exe": "Linter is configured but not installed",
        "skip_no_linter": "No lint command, linter settings or ruff for Python",
        "skip_js": "JavaScript and TypeScript were not linted",
        "skip_python": "Python was not linted",
        "skip_complexity": "Complexity was not measured: it needs ruff and covers Python only",
        "skip_complexity_failed": "Complexity was not measured: ruff gave no usable answer",
        "skip_long_line": "A line over the reading limit of one file was left out",
        "skip_base": "The commit of the last check is gone; the comparison was made as for a first check",
        "no_commits": "{top}: no commits yet, nothing to check.",
        "sum_title": "{name}, commit {head}",
        "sum_last": "Compared with the last check, commit {base}",
        "sum_days": "Compared with {days} days ago, commit {base}",
        "sum_whole": "Compared with nothing: the whole history was looked at",
        "sum_lint_none": "Lint: not checked",
        "sum_lint_ok": "Lint: passed",
        "sum_lint_hits": "Lint: {n} findings ({rules})",
        "sum_lint_failed": "Lint: failed, positions could not be read: {last}",
        "sum_lint_changed": "The linter changed files in the repository",
        "sum_complexity": "Complexity: {n} Python functions over the limit",
        "sum_todos": "TODO, FIXME, HACK: {n}",
        "sum_items": "Open items: {open}, ignored: {ignored}",
        "sum_excluded": "Changed files of a kind that is not read: {n}",
        "sum_ranges": "To read: {n} ranges, {kb} KB",
        "sum_unread": "Left for next time: {n} ranges",
        "sum_dropped": "Not kept for next time, and not looked at until they change again: {n} ranges",
        "sum_unread_no_home": "Did not fit this check, and cannot be remembered without a factory home: {n} ranges",
        "sum_skipped": "Not checked:",
        "nothing": "Nothing to look at: {why}",
        "nothing_changed": "no open items, and no changed code to read",
        "nothing_excluded": "{n} changed files are of a kind that is not read, and nothing else is left to read",
        "bad_scan": "{path}: not a scan of {top}; nothing was written",
        "bad_result": "{path}: {why}; nothing was written",
        "bad_status": "the first STATUS line is not DONE",
        "bad_heading": "this heading must be there exactly once",
        "bad_title": "unknown heading",
        "bad_line_in": "cannot read this line",
        "bad_value": "value not allowed",
        "bad_id": "answer for an unknown item, or a second answer for one",
        "bad_evidence": "resolved without evidence",
        "bad_scenario": "finding without a scenario",
        "P0": "P0, now",
        "P1": "P1, this week",
        "P2": "P2, when you touch it",
        "new": "new",
        "still": "still there",
        "unchecked": "not checked this time",
        "rep_summary": "New {new}, still there {still}, not checked this time {unchecked}, resolved {resolved}, "
                       "ignored {ignored}",
        "rep_when": "When it goes wrong: {text}",
        "rep_found": "Found this time: {severity}, {scenario}",
        "rep_ledger": "{severity} in the ledger",
        "rep_fix": "Fix: {text}",
        "rep_overflow": "Over the limit of {limit} open items: {n}. They are left out of the ledger, and their code "
                        "heads the list of what is not read yet",
        "rep_resolved": "Resolved",
        "rep_gone": "Location is gone",
        "rep_ignored_gone": "Removed from the ignored items: file or function is gone",
        "rep_dropped": "Named a file that is not in the repository, not kept: {n}",
        "rep_suggestions": "Suggestions (not kept in the ledger)",
        "rep_more": "- Left out: {n} more",
        "rep_cost": "Agent cost: {cost}. The main session's own share is not included",
        "rep_lint_hint": "Lint used ruff's bug rules because the repository sets up no linter. To use your own "
                         "command, write it in the lint column of the Repos table in PROJECT.md",
        "cost_unknown": "unknown",
        "cost_partial": "at least {cost}",
    },
    "ko": {
        "open": "열린 항목",
        "ignored": "무시한 항목",
        "unread": "아직 못 읽은 범위",
        "details": "항목 상세",
        "id": "ID",
        "severity": "심각도",
        "location": "위치",
        "kind": "종류",
        "scenario": "문제가 되는 상황",
        "title": "제목",
        "source": "찾은 방법",
        "since": "처음 발견",
        "checks": "열린 점검 수",
        "reason": "이유",
        "header": "마지막 점검: {date}, 커밋 {commit}, 에이전트 비용 {cost}, 다음 ID H{next_id}",
        "covered": "검토 상태: 전체를 읽음",
        "uncovered": "검토 상태: 못 읽은 파일 {n}개",
        "problem": "문제:",
        "fix": "고칠 방향:",
        "evidence": "근거:",
        "evidence_part": "근거: {n}곳 중 {m}곳:",
        "rerun": "다시 뽑기:",
        "bad_line": "{path}:{line}: 이 줄을 읽을 수 없습니다. 직접 고쳐 주세요. 아무것도 쓰지 않았습니다",
        "not_utf8": "{path}: UTF-8이 아닙니다. 아무것도 쓰지 않았습니다",
        "bad_item": "{path}: 다시 읽을 수 없는 항목입니다: {item}. 아무것도 쓰지 않았습니다",
        "no_home": "팩토리 홈이 없습니다. 먼저 /the-factory:init을 실행하세요.",
        "name_taken": "{top}: PROJECT.md 저장소 표에 이 저장소의 행이 없고, {name}은(는) 이미 다른 저장소의 "
                      "이름입니다. 겹치지 않는 이름으로 행을 추가하세요. 아무것도 쓰지 않았습니다",
        "need_reason": "이유를 적어야 합니다.",
        "unknown_id": "{id}은(는) {name}의 열린 항목이 아닙니다.",
        "moved": "{id}을(를) {name}의 무시한 항목으로 옮겼습니다.",
        "skip_refused": "파일을 고치는 옵션(--fix, --write)이 있어 린트 명령을 실행하지 않았습니다",
        "skip_not_run": "린터를 실행하지 못했습니다",
        "skip_timeout": "린터가 시간을 넘겨 중단했습니다",
        "skip_no_exe": "린터 설정은 있지만 설치되어 있지 않습니다",
        "skip_no_linter": "린트 명령, 린터 설정, Python용 ruff가 모두 없습니다",
        "skip_js": "JavaScript와 TypeScript는 린트하지 않았습니다",
        "skip_python": "Python은 린트하지 않았습니다",
        "skip_complexity": "복잡도를 재지 못했습니다. ruff가 필요하고 Python만 잽니다",
        "skip_complexity_failed": "복잡도를 재지 못했습니다. ruff가 쓸 수 있는 답을 주지 않았습니다",
        "skip_long_line": "한 줄이 파일 하나의 읽기 상한보다 길어 그 줄을 뺐습니다",
        "skip_base": "지난 점검 커밋을 찾을 수 없어 첫 점검처럼 비교했습니다",
        "no_commits": "{top}: 커밋이 없어 점검할 것이 없습니다.",
        "sum_title": "{name}, 커밋 {head}",
        "sum_last": "비교 기준: 지난 점검, 커밋 {base}",
        "sum_days": "비교 기준: {days}일 전, 커밋 {base}",
        "sum_whole": "비교 기준: 없음, 전체 이력을 봤습니다",
        "sum_lint_none": "린트: 검사 안 함",
        "sum_lint_ok": "린트: 통과",
        "sum_lint_hits": "린트: 지적 {n}개 ({rules})",
        "sum_lint_failed": "린트: 실패, 위치를 읽지 못함: {last}",
        "sum_lint_changed": "린터가 저장소의 파일을 바꿨습니다",
        "sum_complexity": "복잡도: 기준을 넘은 Python 함수 {n}개",
        "sum_todos": "TODO, FIXME, HACK: {n}개",
        "sum_items": "열린 항목: {open}개, 무시한 항목: {ignored}개",
        "sum_excluded": "읽지 않는 종류의 바뀐 파일: {n}개",
        "sum_ranges": "읽을 범위: {n}개, {kb}KB",
        "sum_unread": "다음으로 미룬 범위: {n}개",
        "sum_dropped": "다음으로 넘기지 못해 다시 바뀔 때까지 보지 않는 범위: {n}개",
        "sum_unread_no_home": "이번에 다 읽지 못했고 팩토리 홈이 없어 기억하지 못하는 범위: {n}개",
        "sum_skipped": "검사 안 함:",
        "nothing": "볼 것 없음: {why}",
        "nothing_changed": "열린 항목이 없고 바뀐 코드 중 읽을 것이 없습니다",
        "nothing_excluded": "바뀐 파일 {n}개는 읽지 않는 종류이고, 그 밖에 읽을 것이 없습니다",
        "bad_scan": "{path}: {top}의 scan 결과가 아닙니다. 아무것도 쓰지 않았습니다",
        "bad_result": "{path}: {why}. 아무것도 쓰지 않았습니다",
        "bad_status": "첫 STATUS 줄이 DONE이 아닙니다",
        "bad_heading": "이 제목이 정확히 한 번 있어야 합니다",
        "bad_title": "모르는 제목입니다",
        "bad_line_in": "이 줄을 읽을 수 없습니다",
        "bad_value": "정해진 값이 아닙니다",
        "bad_id": "모르는 항목에 대한 답이거나 같은 항목에 대한 두 번째 답입니다",
        "bad_evidence": "근거 없이 resolved로 답했습니다",
        "bad_scenario": "문제가 되는 상황이 비어 있습니다",
        "P0": "P0 지금",
        "P1": "P1 이번 주",
        "P2": "P2 만질 때",
        "new": "새로 생김",
        "still": "아직 있음",
        "unchecked": "이번에 확인 안 함",
        "rep_summary": "새로 생김 {new}개, 아직 있음 {still}개, 이번에 확인 안 함 {unchecked}개, 해결됨 {resolved}개, "
                       "무시 {ignored}개",
        "rep_when": "상황: {text}",
        "rep_found": "이번 지적: {severity}, {scenario}",
        "rep_ledger": "장부에는 {severity}",
        "rep_fix": "수정 방향: {text}",
        "rep_overflow": "열린 항목 상한 {limit}개를 넘은 항목: {n}개. 장부에서 빼고, 그 코드를 못 읽은 범위의 "
                        "맨 앞에 넣었습니다",
        "rep_resolved": "해결됨",
        "rep_gone": "위치가 없어짐",
        "rep_ignored_gone": "무시한 항목에서 지움: 파일이나 함수가 없어짐",
        "rep_dropped": "저장소에 없는 파일을 가리켜 버림: {n}개",
        "rep_suggestions": "개선 제안 (장부에 적지 않음)",
        "rep_more": "- 싣지 않은 제안: {n}개",
        "rep_cost": "에이전트 비용: {cost}. 메인 세션 몫은 빠져 있습니다",
        "rep_lint_hint": "저장소에 린터 설정이 없어 ruff의 버그 규칙으로 검사했습니다. 쓰는 명령이 있으면 PROJECT.md "
                         "저장소 표의 lint 칸에 적으세요",
        "cost_unknown": "알 수 없음",
        "cost_partial": "{cost} 이상",
    },
}


def pattern(template):
    """A regex that reads back a line written from a STR template; the values are its named groups."""
    return re.sub(r"\\\{(\w+)\\\}", r"(?P<\1>.*?)", re.escape(template))


# git

def common_dir(top):
    return os.path.realpath(git(top, "rev-parse", "--path-format=absolute", "--git-common-dir"))


# Home and ledger

def has_profile(home):
    return os.path.isfile(os.path.join(home, ".the-factory", "PROJECT.md"))


def marker_home(top):
    """The home named by the marker `init` leaves in the repository, or None."""
    try:
        with open(os.path.join(common_dir(top), "info", "the-factory-home"), encoding="utf-8") as f:
            home = f.read().strip()
    except OSError:
        return None
    return home if home and has_profile(home) else None


def is_linked_worktree(top):
    return os.path.realpath(git(top, "rev-parse", "--path-format=absolute", "--git-dir")) != common_dir(top)


def find_home(top):
    """The nearest ancestor with a PROJECT.md, else the home the repository's marker names. A linked worktree that
    carries its own copy of a tracked home gives way to the marker, so that every checkout writes one ledger."""
    top = path = os.path.abspath(top)
    while True:
        if has_profile(path):
            if path == top and is_linked_worktree(top):
                return marker_home(top) or path
            return path
        if os.path.dirname(path) == path:
            return marker_home(top)
        path = os.path.dirname(path)


def read_profile(home):
    with open(os.path.join(home, ".the-factory", "PROJECT.md"), encoding="utf-8", errors="replace") as f:
        return f.read()


def language(home):
    if is_scratch(home):  # it has no PROJECT.md
        return "en"
    return "ko" if re.search(r"(?m)^language:[ \t]*ko\s*$", read_profile(home)) else "en"


def pipe_rows(text):
    """The cells of every table row in `text`, rule rows left out. `\\|` stays in its cell and becomes `|`."""
    rows = []
    for line in text.split("\n"):
        line = line.strip()
        if not line.startswith("|"):
            continue
        cells = re.split(r"(?<!\\)\|", line[1:])
        if len(cells) > 1 and not cells[-1]:
            cells.pop()
        cells = [c.strip().replace("\\|", "|") for c in cells]
        if not all(re.fullmatch(r":?-{3,}:?", c) for c in cells):
            rows.append(cells)
    return rows


def cell(value):
    return re.sub(r"\s+", " ", value).strip().replace("|", "\\|")


def repository_at(path):
    """The git directory shared by the worktrees of the repository at `path`, or None when there is none."""
    try:
        return common_dir(path)
    except HealthError:
        return None


def main_worktree(top):
    """The folder of the repository's main worktree, the same for all its worktrees; a submodule's is its own. Where
    git does not know it (a bare repository, a separate git directory) the git directory stands for it."""
    common = common_dir(top)
    try:
        return os.path.realpath(os.path.join(common, git(top, "--git-dir=" + common, "config", "core.worktree")))
    except HealthError:  # not set, as in most repositories
        return os.path.dirname(common) if os.path.basename(common) == ".git" else common


def registered(home):
    """(row, repository_at its path) of every row in the home's Repos table."""
    section = re.search(r"(?ms)^## (?:Repos|저장소)[ \t\r]*$(.*?)(?=^## |\Z)", read_profile(home))
    for row in pipe_rows(section.group(1))[1:] if section else []:
        if len(row) < 5:
            continue
        yield row, repository_at(os.path.join(home, os.path.expanduser(row[1].strip("`"))))


def unregistered_name(home, top, rows):
    """The main worktree's path from the home, or its folder name when the home is a worktree of the repository.
    Raises when another repository has that name: they would share one section of the ledger."""
    at_home = repository_at(home) if os.path.exists(os.path.join(home, ".git")) else None
    taken = {row[0] for row, _ in rows}
    if at_home == common_dir(top):
        name = os.path.basename(main_worktree(top))
    else:
        name = os.path.relpath(main_worktree(top), os.path.realpath(home))
        if at_home and at_home not in [common for _, common in rows]:
            taken.add(os.path.basename(main_worktree(home)))
    if name in taken:
        raise HealthError(STR[language(home)]["name_taken"].format(top=top, name=name))
    return name


def profile(home, top):
    """Name, lint command and language of the repository at `top`, from the home's Repos table."""
    if home is None:
        return {"name": os.path.basename(main_worktree(top)), "lint": None, "lang": "en"}
    common, rows = common_dir(top), list(registered(home))
    for row, its_common in rows:
        if its_common == common:
            lint = row[4].strip("`").strip()
            return {"name": row[0], "lint": None if lint in ("", "-", "UNKNOWN") else lint, "lang": language(home)}
    return {"name": unregistered_name(home, top, rows), "lint": None, "lang": language(home)}


@dataclass
class Section:
    """One repository's part of the ledger."""
    commit: str = ""
    date: str = ""
    cost: str = ""
    next_id: int = 1
    status: str = ""  # how many files are not read, "0" for everything read, "" when the ledger does not say
    open: list = field(default_factory=list)
    ignored: list = field(default_factory=list)


class UnreadableLine(Exception):
    """A line of a section that breaks the format; `index` counts from the section's first line."""

    def __init__(self, index):
        super().__init__(index)
        self.index = index


def past_ids(section):
    """The next free ID number: the one written down, or past every ID in use."""
    return max([section.next_id] + [int(i["id"][1:]) + 1 for i in section.open + section.ignored])


def ledger_path(home):
    """The ledger of a factory home, or of a `--dir` folder, which stands for the `.the-factory` of one."""
    return os.path.join(home, *([] if is_scratch(home) else [".the-factory"]), "HEALTH.md")


def read_ledger(home):
    """The ledger's lines with their line ends, so that what is not rewritten stays byte for byte."""
    path = ledger_path(home)
    try:
        with open(path, encoding="utf-8", newline="") as f:
            return f.read().splitlines(keepends=True)
    except FileNotFoundError:
        return []
    except UnicodeDecodeError:
        raise HealthError(STR[language(home)]["not_utf8"].format(path=path))


def section_span(lines, name):
    """Line indexes [start, end) of the `## <name>` section, or None."""
    for start, line in enumerate(lines):
        if line.rstrip() == "## " + name:
            end = start + 1
            while end < len(lines) and not lines[end].startswith("## "):
                end += 1
            return start, end
    return None


def table_columns(table, titles):
    """The item keys of a table with these column titles, in either language and format; None for any other titles."""
    for columns in (COLUMNS[table], OLD_COLUMNS[table]):
        if any(titles == [s[key] for key in columns] for s in STR.values()):
            return columns
    return None


def new_details():
    return {"problem": "", "fix": "", "evidence": [], "evidence_total": 0, "rerun": ""}


def parse_item(table, columns, row):
    """The item in the cells of one table row, None when the row is wrong."""
    if len(row) != len(columns):
        return None
    item = dict({"source": "review"}, **dict(zip(columns, row)))
    location = re.fullmatch(r"`(.+)` (.+)", item.pop("location"))
    if not location or not re.fullmatch(r"H[0-9]+", item["id"]):
        return None
    if item["kind"] not in KINDS or item["source"] not in SOURCES:
        return None
    item.update(path=location[1], function=location[2])
    if table == "ignored":
        return item
    if "scenario" in item:  # 1.6.0
        item.update(new_details(), title=item["scenario"], problem=item.pop("scenario"), checks="1")
    else:
        item.update(new_details())
    if item["severity"] not in SEVERITIES or not re.fullmatch(r"[1-9][0-9]*", item["checks"]):
        return None
    item["checks"] = int(item["checks"])
    return item


def match_any(key, line):
    """The match of a whole line with one STR template, in either language, or None."""
    return next(filter(None, (re.fullmatch(pattern(s[key]), line) for s in STR.values())), None)


def parse_status(line):
    """The value of Section.status in the coverage line, None when it is not one."""
    if match_any("covered", line):
        return "0"
    m = match_any("uncovered", line)
    return m["n"] if m and re.fullmatch(r"[1-9][0-9]*", m["n"]) else None


class DetailBlock:
    """The lines under one `#### H<n>`. Every part is there at most once, in the order of DETAILS."""

    def __init__(self, index):
        self.index = index  # of the heading
        self.values = new_details()
        self.part = -1  # the place in DETAILS of the last part seen
        self.counted = None  # (line index, total, listed) of an evidence title that counts

    def add(self, index, line):
        """Whether the line belongs here."""
        evidence = self.values["evidence"]
        if self.part == DETAILS.index("evidence"):
            place = re.fullmatch(r"- `(.+):([1-9][0-9]*)` `([^`]*)`", line)
            note = re.fullmatch(r"  - (\S.*)", line)
            if place:
                evidence.append({"path": place[1], "line": int(place[2]), "code": place[3], "note": ""})
                return True
            if note and evidence and not evidence[-1]["note"]:
                evidence[-1]["note"] = note[1]
                return True
        for part, key in enumerate(DETAILS[self.part + 1:], self.part + 1):
            if self.start(key, index, line):
                self.part = part
                return True
        return False

    def start(self, key, index, line):
        """Whether the line opens this part; takes its value."""
        if key == "evidence":
            m = match_any("evidence_part", line)
            if m and m["n"].isdecimal() and m["m"].isdecimal() and int(m["n"]) > int(m["m"]):
                self.counted = index, int(m["n"]), int(m["m"])
                return True
            return any(line == s["evidence"] for s in STR.values())
        shape = "`(.+)`" if key == "rerun" else r"(\S.*)"
        m = next(filter(None, (re.fullmatch(re.escape(s[key]) + " " + shape, line) for s in STR.values())), None)
        if m:
            self.values[key] = m[1]
        return bool(m)

    def finish(self):
        """The item keys of the block. Raises when the evidence is not as many places as its title says."""
        listed = len(self.values["evidence"])
        index, total, said = self.counted or (self.index, listed, listed)
        if said != listed:
            raise UnreadableLine(index)
        return dict(self.values, evidence_total=total)


def parse_section(lines):
    """The Section in its `lines`, the first one being `## <name>`. Raises UnreadableLine rather than lose a line. The
    ranges 1.6.0 had not read are left out: format 2 has no place for them."""
    section = Section()
    headings = {"### " + s[t]: t for s in STR.values() for t in ("open", "ignored", "unread", "details")}
    part, columns, header, blocks, block = None, None, False, {}, None
    for index, line in enumerate(lines[1:], 1):
        line = line.rstrip()
        ok = True
        if not line:
            continue
        if not header:
            m = match_any("header", line)
            ok = header = bool(m and m["next_id"].isdecimal())
            if ok:
                section.commit, section.date, section.cost = (
                    "" if m[k] == "-" else m[k] for k in ("commit", "date", "cost"))
                section.next_id = int(m["next_id"])
        elif line in headings:
            part, columns, block = headings[line], None, None
        elif part is None:
            status = None if section.status else parse_status(line)
            ok = status is not None
            section.status = status or ""
        elif part == "unread":
            ok = line.startswith("- ")
        elif part == "details":
            heading = re.fullmatch(r"#### (H[0-9]+)", line)
            if heading:
                ok = heading[1] not in blocks
                block = blocks[heading[1]] = DetailBlock(index)
            else:
                ok = block is not None and block.add(index, line)
        elif line.lstrip().startswith("|"):
            for row in pipe_rows(line):  # none for the rule under the column titles
                if columns is None:
                    columns = table_columns(part, row)
                    ok = columns is not None
                    continue
                item, items = parse_item(part, columns, row), getattr(section, part)
                # a detail block could not tell two open items with one ID apart
                ok = item is not None and not (part == "open" and any(i["id"] == item["id"] for i in items))
                if ok:
                    items.append(item)
        else:
            ok = False
        if not ok:
            raise UnreadableLine(index)
    items = {item["id"]: item for item in section.open}
    for ident, block in blocks.items():
        if ident not in items:
            raise UnreadableLine(block.index)
        items[ident].update(block.finish())
    section.next_id = past_ids(section)
    return section


def load_section(home, name):
    """The repository's section; an empty one when the ledger has none. Refuses any line it would lose."""
    lines = read_ledger(home)
    span = section_span(lines, name)
    if not span:
        return Section()
    try:
        return parse_section(lines[slice(*span)])
    except UnreadableLine as e:
        raise HealthError(STR[language(home)]["bad_line"].format(path=ledger_path(home), line=span[0] + e.index + 1))


def one_line(text):
    return " ".join(text.split())


def code_line(text):
    """Code or a command on one line, its inner spaces kept."""
    return " ".join(text.splitlines()).strip()


def detail_lines(item, s):
    """An item's detail block. A part without a value is left out, and so is a block without parts."""
    out = ["%s %s" % (s[key], one_line(item[key])) for key in ("problem", "fix") if item[key].strip()]
    places = item["evidence"]
    if item["evidence_total"] > len(places):
        out.append(s["evidence_part"].format(n=item["evidence_total"], m=len(places)))
    elif places:
        out.append(s["evidence"])
    for place in places:
        out.append("- `%s:%d` `%s`" % (place["path"], place["line"], code_line(place["code"]).replace("`", "'")))
        if place["note"].strip():
            out.append("  - " + one_line(place["note"]))
    if item["rerun"].strip():
        out.append("%s `%s`" % (s["rerun"], code_line(item["rerun"])))
    return ["", "#### " + item["id"]] + out if out else []


def render_section(home, name, section, lang):
    """The section as text. Refuses what load_section would not read back."""
    s = STR[lang]
    values = {k: cell(getattr(section, k)) or "-" for k in ("commit", "date", "cost")}
    try:
        next_id = past_ids(section)
    except ValueError:  # an ID that is none; its row is refused below
        next_id = section.next_id
    out = ["## " + name, s["header"].format(next_id=next_id, **values)]
    if section.status:
        out.append(s["covered"] if section.status == "0" else s["uncovered"].format(n=section.status))
    for table, keys in COLUMNS.items():
        out += ["", "### " + s[table], "| %s |" % " | ".join(s[k] for k in keys),
                "|%s" % (" --- |" * len(keys))]
        for item in getattr(section, table):
            # a path keeps its own spaces: collapsing them would name another file
            function = cell(item["function"].replace("`", "")) or "-"
            location = "`%s` %s" % (item["path"].replace("|", "\\|"), function)
            out.append("| %s |" % " | ".join(location if k == "location" else cell(str(item[k])) for k in keys))
    out += ["", "### " + s["details"]]
    for item in section.open:
        out += detail_lines(item, s)
    text = "".join(line + "\n" for line in out)
    lines = text.splitlines(keepends=True)  # as read_ledger splits it
    try:
        parse_section(lines)
    except UnreadableLine as e:
        raise HealthError(s["bad_item"].format(path=ledger_path(home), item=lines[e.index].rstrip()))
    return text


def store_section(home, name, section, lang):
    """Replace the repository's section, or append it, and swap the new file in whole."""
    path = os.path.realpath(ledger_path(home))
    lines = read_ledger(home)
    span = section_span(lines, name)
    block = render_section(home, name, section, lang)
    if span:
        before, after = "".join(lines[:span[0]]), "".join(lines[span[1]:])
        if after:
            block += "\n"
    else:
        before, after = "".join(lines), ""
        if before:
            before += "\n" if before.endswith("\n") else "\n\n"
    write_atomic(path, before + block + after)


# Lint

def run_command(command, top, merge=True):
    """(exit code, stdout, stderr) of `command` run at `top`; a string goes through the shell. The code is None when
    it ran out of time. `merge` keeps stderr in its place inside stdout. Output goes to files, so no pipe fills up.
    ruff is told through the environment to leave no cache and to print positions; the command's options still win."""
    env = dict(os.environ, RUFF_NO_CACHE="true", RUFF_OUTPUT_FORMAT="concise")
    with tempfile.TemporaryFile() as out, tempfile.TemporaryFile() as err:
        try:
            process = subprocess.Popen(command, shell=isinstance(command, str), cwd=top, env=env,
                                       start_new_session=True,
                                       stdin=subprocess.DEVNULL, stdout=out, stderr=out if merge else err)
        except OSError as e:
            return 126, "", str(e)
        try:
            code = process.wait(LINT_TIMEOUT)
        except subprocess.TimeoutExpired:
            code = None
        finally:
            if process.returncode is None:  # out of time, interrupted or told to stop: take the children along
                os.killpg(process.pid, signal.SIGKILL)
                process.wait()
        texts = []
        for f in (out, err):
            f.seek(0)
            texts.append(f.read().decode("utf-8", errors="replace"))
        return (code, *texts)


def lint_hit(path, line, rule, message):
    return {"path": path, "line": line, "rule": rule, "message": message}


def text_hits(top, output):
    """The findings in `path:line: message` and `path:line:column: message` lines."""
    hits = []
    for line in output.split("\n"):
        m = re.match(r"(.+?):(\d+)(?::(\d+))?:\s*(.*)$", line.strip())
        path = m and repo_path(top, m[1])
        if path:
            rule = re.match(r"[A-Z]+[0-9]+", m[4])
            hits.append(lint_hit(path, int(m[2]), rule[0] if rule else "-", m[4]))
    return hits


def eslint_hits(top, output):
    """The findings in ESLint's JSON report; none when the output is not one."""
    try:
        return [lint_hit(path, m.get("line", 1), m.get("ruleId") or "-", m.get("message", ""))
                for report in json.loads(output)
                for path in [repo_path(top, report["filePath"])] if path
                for m in report["messages"]]
    except (ValueError, KeyError, TypeError, AttributeError):
        return []


def run_linter(top, command, reader=text_hits):
    """One linter's outcome. `skip` is the STR key of why it did not run, else None."""
    code, out, err = run_command(command, top, merge=reader is text_hits)
    if code is None:
        return {"skip": "skip_timeout", "why": "", "ok": None, "hits": [], "tail": ""}
    hits = reader(top, out)
    lines = (err + out).rstrip().split("\n")
    if code in (126, 127) and not hits:  # the shell's "cannot execute" and "not found"
        return {"skip": "skip_not_run", "why": lines[-1].strip(), "ok": None, "hits": [], "tail": ""}
    tail = "" if hits or code == 0 else "\n".join(lines[-TAIL_LINES:])
    return {"skip": None, "ok": code == 0 and not hits, "hits": hits, "tail": tail}


def has_ruff_config(top):
    """Whether a tracked file outside the fixture folders configures ruff."""
    for path in git(top, "ls-files", "-z").split("\0"):
        parts = path.split("/")
        if FIXTURE_DIRS.intersection(parts[:-1]):
            continue
        if parts[-1] in ("ruff.toml", ".ruff.toml"):
            return True
        if parts[-1] == "pyproject.toml":
            try:
                with open(os.path.join(top, path), encoding="utf-8", errors="replace") as f:
                    if re.search(r"(?m)^[ \t]*\[tool\.ruff[.\]]", f.read()):
                        return True
            except OSError:  # tracked but deleted
                pass
    return False


def ruff_check(*options):
    # --no-fix: a repository's own settings may turn fixing on
    return ["ruff", "check", "--no-cache", "--no-fix", *options, "--output-format", "concise", "."]


def work_state(top):
    """What a linter could have changed. The diff also sees a second edit to an already modified file, the hashes an
    edit to an untracked one."""
    state = [git(top, "--no-optional-locks", *args)
             for args in (("status", "--porcelain"), ("diff", "HEAD", "--no-ext-diff", "--no-textconv"))]
    untracked = git(top, "ls-files", "--others", "--exclude-standard", "-z").split("\0")
    return state + [(path, file_hash(os.path.join(top, path))) for path in untracked if path]


def run_lint(top, command, files):
    """Lint the repository with the profile's command, else its own linters, else ruff's bug rules.
    `files` are the relative paths of the tracked and new files."""
    result = {"source": "none", "commands": [], "ok": None, "hits": [], "tail": "", "skipped": [],
              "changed_files": False}
    tails, tried = [], set()  # tried: linters run, failed or found missing

    def skip(what, detail=""):
        result["skipped"].append({"what": what, "detail": detail})

    def run(source, name, argv, reader=text_hits):
        shown = argv if isinstance(argv, str) else " ".join(argv)
        tried.add(name)
        got = run_linter(top, argv, reader)
        result["source"] = source
        result["commands"].append(shown)
        if got["skip"]:
            skip(got["skip"], ": ".join(filter(None, (shown, got["why"]))))
            return
        result["ok"] = got["ok"] and result["ok"] is not False
        result["hits"] += got["hits"]
        tails.append(got["tail"])

    before = work_state(top)
    python = any(f.endswith(".py") for f in files)
    javascript = any(f.endswith(JS_SUFFIXES) for f in files)
    if command:
        if re.search(r"(?:^|\s)--(?:fix|fix-only|write)(?![\w-])", command):
            result["source"] = "profile"
            skip("skip_refused", command)
        else:
            run("profile", "profile", command)
    else:
        ruff = shutil.which("ruff")
        ruff_config = has_ruff_config(top)
        eslint_config = any(n.startswith(("eslint.config.", ".eslintrc")) for n in os.listdir(top))
        eslint = os.path.join("node_modules", ".bin", "eslint")
        if ruff_config:
            if ruff:
                run("repo", "ruff", ruff_check())
            else:
                tried.add("ruff")
                skip("skip_no_exe", "ruff")
        if eslint_config:
            if os.access(os.path.join(top, eslint), os.X_OK):
                run("repo", "eslint", [eslint, "--format", "json", "."], eslint_hits)
            else:
                tried.add("eslint")
                skip("skip_no_exe", "eslint")
        if result["source"] == "none" and ruff and python and not ruff_config:
            run("fallback", "ruff", ruff_check("--isolated", "--select", "E9,F,B"))
        if javascript and "eslint" not in tried:
            skip("skip_js", "ESLint")
        if python and "ruff" not in tried and (result["source"] == "repo" or result["skipped"]):
            skip("skip_python", "ruff")
        if result["source"] == "none" and not result["skipped"]:
            skip("skip_no_linter")
    result["tail"] = "\n".join(filter(None, tails))
    result["changed_files"] = work_state(top) != before
    return result


def complexity(top):
    """ruff's C901 findings, or None when ruff could not tell."""
    if not shutil.which("ruff"):
        return None
    code, out, _ = run_command(ruff_check("--select", "C901"), top, merge=False)
    if code not in (0, 1):
        return None
    return [h for h in text_hits(top, out) if h["rule"] == "C901"]


def rule_counts(hits):
    """Findings per rule, the most frequent first, each with up to three places."""
    places = collections.defaultdict(list)
    for h in hits:
        places[h["rule"]].append("%s:%d" % (h["path"], h["line"]))
    return [{"rule": rule, "count": len(at), "examples": at[:3]}
            for rule, at in sorted(places.items(), key=lambda entry: -len(entry[1]))]


# Choosing what to read

def empty_tree(top):
    return git(top, "hash-object", "-t", "tree", os.devnull)


def find_commit(top, recorded):
    """The full hash of a commit the ledger names, or None when the repository does not have it."""
    if not re.fullmatch(r"[0-9a-f]{4,64}", recorded or ""):
        return None
    try:
        return git(top, "rev-parse", "--verify", "--quiet", recorded + "^{commit}")
    except HealthError:  # rewritten history
        return None


def is_ancestor(top, recorded, head):
    """Whether `head` contains the commit the ledger names; an unknown one it does not."""
    commit = find_commit(top, recorded)
    try:
        return commit is not None and git(top, "merge-base", "--is-ancestor", commit, head) == ""
    except HealthError:  # git's way to say no
        return False


def base_commit(top, recorded):
    """(commit to compare with, whether it is the recorded one). Without the recorded commit it is the last one
    before the churn window, and the empty tree when the repository is younger than that."""
    commit = find_commit(top, recorded)
    if commit:
        return commit, True
    old = git(top, "rev-list", "-1", "--before=%d.days" % CHURN_DAYS, "HEAD")
    return old or empty_tree(top), False


def new_files(top):
    """The files git does not track and does not ignore."""
    return nul_list(git(top, "ls-files", "--others", "--exclude-standard", "-z"))


def changed_files(top, base):
    """Paths that differ between `base` and the work folder, new files included. Deleted ones are named too."""
    changed = nul_list(git(top, "diff", "--name-only", "-z", "--no-ext-diff", "--no-color", "--no-renames", base))
    return list(dict.fromkeys(changed + new_files(top)))


def is_code(top, path):
    """Whether a file's name, kind and first bytes let it be read."""
    *folders, name = path.split("/")
    if SKIPPED_DIRS.intersection(folders) or name in SKIPPED_NAMES or name.lower().endswith(SKIPPED_SUFFIXES):
        return False
    full = os.path.join(top, path)
    try:
        if not stat.S_ISREG(os.lstat(full).st_mode):
            return False
        with open(full, "rb") as f:
            return b"\0" not in f.read(8000)
    except OSError:
        return False


def reviewable(top, paths):
    """`paths` without documents, images, fixtures, lock files, binaries, links and generated files."""
    code = [path for path in paths if is_code(top, path)]
    marks = git(top, "check-attr", "-z", "--stdin", "linguist-generated",
                stdin="".join(path + "\0" for path in code)).split("\0")
    generated = {path for path, value in zip(marks[::3], marks[2::3]) if value in ("set", "true")}
    return [path for path in code if path not in generated]


def range_lines(top, r):
    return read_lines(top, r["path"])[max(1, r["start"]) - 1:r["end"]]


def runs(numbers):
    """Line numbers as [start, end] pairs of neighbours."""
    pairs = []
    for n in sorted(numbers):
        if pairs and n == pairs[-1][1] + 1:
            pairs[-1][1] = n
        else:
            pairs.append([n, n])
    return pairs


def around(start, end, total):
    return max(1, start - CONTEXT_LINES), min(total, end + CONTEXT_LINES)


def parse_python(lines):
    """The syntax tree, or None when Python cannot read the file."""
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        try:
            return ast.parse(b"".join(lines))
        except (SyntaxError, ValueError, RecursionError, MemoryError):
            return None


def node_lines(node):
    return min([node.lineno] + [d.lineno for d in node.decorator_list]), node.end_lineno


def outer_functions(node):
    """Line ranges of the functions and methods below `node` that are not inside another function."""
    for child in ast.iter_child_nodes(node):
        if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef)):
            yield node_lines(child)
        elif not isinstance(child, ast.expr):
            yield from outer_functions(child)


def definitions(node, scope=""):
    """(qualified name, line range) of every function and class below `node`."""
    for child in ast.iter_child_nodes(node):
        if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            yield scope + child.name, node_lines(child)
            yield from definitions(child, scope + child.name + ".")
        elif not isinstance(child, ast.expr):
            yield from definitions(child, scope)


def locate_python(tree, function):
    """The definition whose qualified name ends in `function`, else in its last name; the outermost one first."""
    found = sorted(definitions(tree), key=lambda entry: entry[0].count("."))
    for wanted in (function, function.split(".")[-1]):
        for name, span in found:
            if ("." + name).endswith("." + wanted):
                return span
    return None


def locate_text(lines, name):
    """The lines around what looks like the definition of `name`, else around its first mention."""
    word = r"(?<![\w$])%s(?![\w$])" % re.escape(name)
    definition = re.compile(
        r"\b(?:function\*?|def|func|fn|class)\s+(?:\([^()]*\)\s*)?{0}"  # the parentheses hold a Go receiver
        r"|{0}\s*=(?![=>])"
        r"|{0}\s*:\s*(?:async\s+)?function\b"
        r"|^\s*(?:[\w$<>\[\],*&]+\s+)*{0}\s*\((?:[^()]|\([^()]*\))*\)"
        r"\s*(?:(?::|->|throws\b)[^;{{}}()]*)?\{{".format(word))
    texts = [line.decode("utf-8", errors="replace") for line in lines]
    for wanted in (definition, re.compile(word)):
        for n, text in enumerate(texts, 1):
            if name in text and wanted.search(text):
                return around(n, n, len(lines))
    return None


def locate(top, path, function):
    """The line range of `function` in a file of the repository: all of it for "-", None when it is not there."""
    lines = read_lines(top, path) if repo_path(top, path) else []
    function = function.split("(")[0].strip()
    if not lines or not function:
        return None
    if function == "-":
        return 1, len(lines)
    tree = parse_python(lines) if path.endswith(".py") else None
    return locate_python(tree, function) if tree else locate_text(lines, function.split(".")[-1])


def changed_lines(top, base, path):
    """Numbers of the lines that differ from `base`. Where lines were only deleted, the line before stands for them."""
    diff = git(top, "--literal-pathspecs", "diff", "-U0", "--inter-hunk-context=0", "--text", "--no-ext-diff",
               "--no-textconv", "--no-color", "--no-renames", base, "--", path)
    changed = set()
    for start, count in re.findall(r"(?m)^@@ -\S+ \+(\d+)(?:,(\d+))? @@", diff):
        first = max(1, int(start))
        changed.update(range(first, first + max(1, int(count or 1))))
    return changed


def changed_ranges(top, base, path, is_new, flagged):
    """The line ranges to read of a changed file. All of a file git does not track is changed, also when `base` has
    it. `flagged` are the lines with a complexity finding."""
    lines = read_lines(top, path)
    if is_new or sum(map(len, lines)) <= WHOLE_FILE:
        return [(1, len(lines))]
    changed = changed_lines(top, base, path)
    tree = parse_python(lines) if path.endswith(".py") else None
    functions = {span: set(range(span[0], span[1] + 1)) for span in (outer_functions(tree) if tree else ())}
    touched = [span for span, body in functions.items() if body & changed]
    outside = changed.difference(*functions.values())
    complex_ones = [span for span, body in functions.items() if body & flagged and span not in touched]
    # in the file's order, so that a cap cuts the changed code once
    return sorted(touched + [around(start, end, len(lines)) for start, end in runs(outside)]) + complex_ones


def as_ranges(numbers_by_path):
    return [{"path": path, "start": start, "end": end}
            for path, numbers in numbers_by_path.items() for start, end in runs(numbers)]


def in_order(left):
    """The ranges of `left`, by path the place in the queue of each line: a range stands where its first line does."""
    return sorted(as_ranges(left),
                  key=lambda r: min(left[r["path"]][n] for n in range(r["start"], r["end"] + 1)))


def choose(top, wanted):
    """Split `wanted`, the most important first, into (what to read, what does not fit the caps). Lines a file does
    not have and lines over FILE_CAP, which never fit, are in neither. The ranges of one file are merged. What does
    not fit keeps its order, also inside a file: it is the next check's queue, where nothing may wait forever."""
    taken, left = collections.defaultdict(set), collections.defaultdict(dict)
    total, used, closed, full = 0, collections.Counter(), set(), False
    for place, r in enumerate(wanted):
        path = r["path"]
        lines = read_lines(top, path)
        for n in range(max(1, r["start"]), min(r["end"], len(lines)) + 1):
            size = len(lines[n - 1])
            if n in taken[path] or size > FILE_CAP:
                continue
            full = full or (path not in closed and total + size > TOTAL_CAP)
            if not full and used[path] + size > FILE_CAP:
                closed.add(path)
            if full or path in closed:  # both for good, so no line left is taken later
                left[path].setdefault(n, place)
            else:
                taken[path].add(n)
                total += size
                used[path] += size
    return as_ranges(taken), in_order(left)


def commit_counts(top):
    """How many commits touched each path in the churn window."""
    return collections.Counter(nul_list(git(top, "log", "--since=%d.days" % CHURN_DAYS, "--name-only", "-z",
                                            "--format=", "--no-show-signature", "--no-renames", "HEAD")))


def todo_hits(top, paths):
    """The TODO, FIXME and HACK comments, as lint findings with the word as their rule."""
    word, marker = re.compile(rb"\b(TODO|FIXME|HACK)\b"), re.compile(rb"#|//|/\*|<!--|--|^\s*\*")
    hits = []
    for path in paths:
        for n, line in enumerate(read_lines(top, path), 1):
            # two searches: one pattern for both takes quadratic time on a long line
            comment = word.search(line) and marker.search(line)
            m = comment and word.search(line, comment.end())
            if m:
                text = line.decode("utf-8", errors="replace").strip()
                hits.append(lint_hit(path, n, m[1].decode(), text[:200]))
    return hits


def by_weight(paths, churn, findings):
    """Often changed files with findings first."""
    found = collections.Counter(h["path"] for h in findings)
    return sorted(paths, key=lambda path: (-max(1, churn[path]) * (1 + min(found[path], 5)), path))


def item_range(top, item):
    """The lines of an item's function. When it is gone it may have been renamed: the whole file tells."""
    span = locate(top, item["path"], item["function"]) or locate(top, item["path"], "-")
    return span and {"path": item["path"], "start": span[0], "end": span[1]}


def is_large_file(top, r):
    """Whether a range is all of a file over WHOLE_FILE."""
    lines = read_lines(top, r["path"])
    return (r["start"], r["end"]) == (1, len(lines)) and sum(map(len, lines)) > WHOLE_FILE


def wanted_ranges(top, base, section, code, changed, complex_hits):
    """What there is to read, the most important first: open items, what was left last time, changed code. An item
    that asks for a whole large file, which it does at every check, comes after all of these.
    `code` are the reviewable paths, `changed` those that changed, in order."""
    of_items = list(filter(None, (item_range(top, item) for item in section.open if item["path"] in code)))
    whole = [r for r in of_items if is_large_file(top, r)]
    wanted = [r for r in of_items if r not in whole]
    wanted += [r for r in section.unread if r["path"] in code]
    new = set(new_files(top))
    for path in changed:
        flagged = {h["line"] for h in complex_hits if h["path"] == path}
        wanted += [{"path": path, "start": start, "end": end}
                   for start, end in changed_ranges(top, base, path, path in new, flagged)]
    return wanted + whole


def not_checked(top, section, recorded, files, complex_hits, wanted):
    """What the scan itself could not check, in the form of run_lint's `skipped`."""
    skipped = []
    if complex_hits is None:
        failed = shutil.which("ruff") and any(path.endswith(".py") for path in files)
        skipped.append({"what": "skip_complexity_failed" if failed else "skip_complexity", "detail": ""})
    if section.commit and not recorded:
        skipped.append({"what": "skip_base", "detail": section.commit})
    long = dict.fromkeys(r["path"] for r in wanted if any(len(line) > FILE_CAP for line in range_lines(top, r)))
    return skipped + [{"what": "skip_long_line", "detail": path} for path in long]


def scan(top, lang):
    """Everything one check knows before an agent reads: the signals, the ledger's items and what to read.
    `lang` is used without a home. `skipped` holds the lint step's entries too."""
    home = find_home(top)
    repo = profile(home, top)
    lang = repo["lang"] if home else lang
    try:
        head = git(top, "rev-parse", "--verify", "--quiet", "HEAD")
    except HealthError:
        raise HealthError(STR[lang]["no_commits"].format(top=top))
    section = load_section(home, repo["name"]) if home else Section()
    base, recorded = base_commit(top, section.commit)
    files = listed_files(top)
    lint = run_lint(top, repo["lint"], files)
    complex_hits = complexity(top) if any(path.endswith(".py") for path in files) else None
    code = set(reviewable(top, files))
    changed = set(changed_files(top, base)).intersection(files)
    counts = commit_counts(top)
    ordered = by_weight(changed & code, counts, lint["hits"] + (complex_hits or []))
    wanted = wanted_ranges(top, base, section, code, ordered, complex_hits or [])
    ranges, unread = choose(top, wanted)
    skipped = lint["skipped"] + not_checked(top, section, recorded, files, complex_hits, wanted)
    return {"top": top, "name": repo["name"], "home": home, "lang": lang, "head": head, "base": base,
            "base_recorded": recorded, "lint": lint, "complexity": complex_hits,
            "todos": todo_hits(top, sorted(code)), "churn": {path: counts[path] for path in ordered},
            "ranges": ranges, "unread": unread, "unread_before": section.unread, "open": section.open,
            "ignored": section.ignored, "skipped": skipped, "excluded": len(changed - code)}


# Merging the reviewer's result

def result_parts(text):
    """The text under each of the result's four headings."""
    status = re.search(r"(?m)^STATUS:(.*)$", text)
    if not status or status[1].strip() != "DONE":
        raise ResultError("bad_status")
    pieces = re.split(r"(?m)^## +(.*?)[ \t\r]*$", text)
    titles, wanted = pieces[1::2], (*RESULT_COLUMNS, "Not read")
    for title in wanted:
        if titles.count(title) != 1:
            raise ResultError("bad_heading", "## " + title)
    for title in titles:
        if title not in wanted:
            raise ResultError("bad_title", "## " + title)
    return dict(zip(pieces[1::2], pieces[2::2]))


def is_blank(text):
    """Whether a value is missing or a word that stands for nothing."""
    return text.lower().rstrip(".") in ("", "-", "–", "—", "none", "n/a", "없음")


def result_lines(body):
    """The lines that say something: not the blank ones, nor a "none" that fills an empty section."""
    lines = [line.strip() for line in body.split("\n")]
    return [line for line in lines if not is_blank(re.sub(r"^- ", "", line))]


def result_rows(parts, title):
    """The rows of one table as dicts. A line that is no row of it is refused, so that nothing is lost unseen."""
    columns, rows = RESULT_COLUMNS[title], []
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


def parse_findings(parts):
    findings = []
    for row in result_rows(parts, "Findings"):
        require(row, "severity", SEVERITIES)
        require(row, "kind", KINDS)
        if is_blank(row["scenario"]):
            raise ResultError("bad_scenario", row["file"])
        findings.append({"severity": row["severity"], "path": row["file"].strip("`"),
                         "function": function_name(row["function"]), "kind": row["kind"],
                         "scenario": row["scenario"], "fix": "" if is_blank(row["fix"]) else row["fix"]})
    return findings


def parse_not_read(parts):
    ranges = []
    for line in result_lines(parts["Not read"]):
        found = parse_range(line[2:].replace("`", "")) if line.startswith("- ") else None
        # a second range on the line would end up in the path
        if not found or found["start"] > found["end"] or re.search(r" L\d+(?:-\d|[,;])", found["path"]):
            raise ResultError("bad_line_in", line)
        ranges.append(found)
    return ranges


def parse_result(text):
    """The reviewer's work file: `answers` by item ID as (answer, evidence), `findings`, `suggestions`, `not_read`.
    Raises ResultError when it breaks the format."""
    parts = result_parts(text)
    suggestions = [{"path": row["file"].strip("`"), "function": function_name(row["function"]),
                    "suggestion": row["suggestion"]} for row in result_rows(parts, "Suggestions")]
    return {"answers": parse_answers(parts), "findings": parse_findings(parts),
            "suggestions": suggestions, "not_read": parse_not_read(parts)}


def item_key(item):
    """What makes two items the same one."""
    if item["source"] != "review":
        return item["source"], item["path"], item["function"]
    return item["path"], function_name(item["function"]), item["kind"]


def split_known(top, entries):
    """`entries` with their path relative to the repository, and those that name no file of it."""
    known, unknown = [], []
    for entry in entries:
        path = repo_path(top, entry["path"])
        if path:
            known.append(dict(entry, path=path))
        else:
            unknown.append(entry)
    return known, unknown


def names_function(text, item):
    """Whether the name of an item's function is in the text of its file; always for code outside a function."""
    word = r"[\w$]+"
    name = re.findall(word, function_name(item["function"]).split(".")[-1])
    return not name or not set(name).isdisjoint(re.findall(word, text))


def is_still_there(top, item):
    """Whether an item's file exists and has the function's name in it."""
    path = repo_path(top, item["path"])
    return bool(path) and names_function(b"".join(read_lines(top, path)).decode("utf-8", errors="replace"), item)


def text_at(top, commit, path):
    """A file's text at a commit, or None when it was not there."""
    try:
        return git(top, "cat-file", "blob", "%s:%s" % (commit, path))
    except HealthError:
        return None


def seen_removals(top, commit, head, items):
    """The `items` whose removal the history shows: there at the ledger's `commit`, which `head` contains, and not
    there now. Any other missing file or function may be on another branch, or was never committed."""
    missing = [item for item in items if not is_still_there(top, item)]
    if not missing or not is_ancestor(top, commit, head):
        return []
    before = {path: text_at(top, commit, path) for path in {item["path"] for item in missing}}
    return [item for item in missing
            if before[item["path"]] is not None and names_function(before[item["path"]], item)]


def judge_open(section, scanned, answers, findings, removed):
    """The ledger's open items by what became of them, each with the `fix` or `evidence` the reviewer gave. `found` is
    this run's finding on the item when it says something else than the ledger. One whose file is missing is gone
    when it is in `removed`, else unchecked, whatever the reviewer answered."""
    # an item added or moved by hand after the scan is not the one the reviewer answered for
    asked = {(item["id"], item_key(item)) for item in scanned["open"]}
    outcome = {"still": [], "resolved": [], "unchecked": [], "gone": []}
    for item in section.open:
        key = item_key(item)
        status, evidence = "unchecked", ""
        if (item["id"], key) in asked:
            status, evidence = answers.get(item["id"], (status, evidence))
        finding = findings.get(key)
        if finding:
            status = "still"
        if not repo_path(scanned["top"], item["path"]):
            status = "gone" if item in removed else "unchecked"
        differs = finding and any(finding[k] != item[k] for k in ("severity", "scenario"))
        outcome[status].append(dict(item, fix=finding["fix"] if finding else "", evidence=evidence,
                                    found=finding if differs else None))
    return outcome


def shown_severity(item):
    """The graver one of the ledger's severity and this run's."""
    return min(item["severity"], (item.get("found") or item)["severity"])


def rank(item):
    return item["severity"], item["since"], int(item["id"][1:])


def merge(section, scanned, result, today):
    """(the ledger's section after this check, what became of every item). `section` is the ledger as it is now, which
    a human may have changed since the scan. `unread` holds every range left, `unread_lost` how many do not fit."""
    top = scanned["top"]
    ids = {item["id"] for item in section.open + section.ignored + scanned["open"] + scanned["ignored"]}
    for unknown_id in result["answers"].keys() - ids:
        raise ResultError("bad_id", unknown_id)
    known, dropped = split_known(top, result["findings"])
    not_read, dropped_ranges = split_known(top, result["not_read"])
    # the last one of a key stays: the most severe
    findings = {item_key(f): f for f in sorted(known, key=lambda f: f["severity"], reverse=True)}
    open_keys = {item_key(item) for item in section.open}
    # an open item of the scan that the ledger no longer has was ignored or deleted by a human since
    for key in {item_key(item) for item in section.ignored + scanned["open"]} - open_keys:
        findings.pop(key, None)
    removed = seen_removals(top, section.commit, scanned["head"], section.open + section.ignored)
    outcome = judge_open(section, scanned, result["answers"], findings, removed)
    fresh = sorted((f for key, f in findings.items() if key not in open_keys), key=lambda f: f["severity"])
    first_id = past_ids(section)
    outcome["new"] = [dict(f, id="H%d" % n, since=today) for n, f in enumerate(fresh, first_id)]
    ranked = sorted(outcome["new"] + outcome["still"] + outcome["unchecked"],
                    key=lambda item: (shown_severity(item), rank(item)))
    kept, overflow = sorted(ranked[:MAX_OPEN], key=rank), ranked[MAX_OPEN:]
    for status in ("new", "still", "unchecked"):
        outcome[status] = [item for item in kept if item in outcome[status]]
    again = list(filter(None, (item_range(top, item) for item in overflow)))
    since_scan = [r for r in section.unread if r not in scanned["unread_before"]]
    unread = list({show_range(r): r for r in again + since_scan + not_read + scanned["unread"]}.values())
    ignored = [item for item in section.ignored if item not in removed]
    outcome.update(overflow=overflow, dropped=dropped + dropped_ranges, ignored=ignored, unread=unread,
                   ignored_gone=[item for item in section.ignored if item not in ignored],
                   unread_lost=max(0, len(unread) - MAX_UNREAD))
    return Section(commit=scanned["head"], date=today, next_id=first_id + len(fresh), open=kept, ignored=ignored,
                   unread=unread[:MAX_UNREAD], unread_more=outcome["unread_lost"]), outcome


# Reports

def range_list(ranges, s):
    """One line per range, the first MAX_UNREAD of them."""
    more = len(ranges) - MAX_UNREAD
    return ["- " + show_range(r) for r in ranges[:MAX_UNREAD]] + ([s["more"].format(n=more)] if more > 0 else [])


def lint_summary(lint, s):
    if lint["hits"]:
        rules = ", ".join("%s %d" % (r["rule"], r["count"]) for r in rule_counts(lint["hits"]))
        return s["sum_lint_hits"].format(n=len(lint["hits"]), rules=rules)
    if lint["ok"] is None:
        return s["sum_lint_none"]
    return s["sum_lint_ok"] if lint["ok"] else s["sum_lint_failed"].format(last=lint["tail"].split("\n")[-1])


def lint_lines(lint, s):
    return [lint_summary(lint, s)] + ([s["sum_lint_changed"]] if lint["changed_files"] else [])


def nothing_to_look_at(found):
    return not found["ranges"] and not found["open"]


def reading_summary(found, s):
    """What will be read, or why there is nothing to look at."""
    if nothing_to_look_at(found):
        why = s["nothing_excluded"].format(n=found["excluded"]) if found["excluded"] else s["nothing_changed"]
        return [s["nothing"].format(why=why)]
    size = sum(len(line) for r in found["ranges"] for line in range_lines(found["top"], r))
    return [s["sum_ranges"].format(n=len(found["ranges"]), kb=round(size / 1024))] + range_list(found["ranges"], s)


def unread_summary(found, s):
    """What did not fit, split by what the ledger will carry over: it lists MAX_UNREAD ranges."""
    unread = found["unread"]
    if not unread:
        return []
    if not found["home"]:
        return [s["sum_unread_no_home"].format(n=len(unread))] + range_list(unread, s)
    kept = unread[:MAX_UNREAD]
    out = [s["sum_unread"].format(n=len(kept))] + range_list(kept, s)
    if len(unread) > len(kept):
        out.append(s["sum_dropped"].format(n=len(unread) - len(kept)))
    return out


def base_summary(found, s):
    if found["base_recorded"]:
        return s["sum_last"].format(base=found["base"][:7])
    if found["base"] == empty_tree(found["top"]):
        return s["sum_whole"]
    return s["sum_days"].format(days=CHURN_DAYS, base=found["base"][:7])


def skipped_lines(found, s):
    return [": ".join(filter(None, (s[e["what"]], e["detail"]))) for e in found["skipped"]]


def skipped_summary(found, s):
    return [s["sum_skipped"]] + ["- " + line for line in skipped_lines(found, s)] if found["skipped"] else []


def excluded_summary(found, s):
    return [s["sum_excluded"].format(n=found["excluded"])] if found["excluded"] else []


def scan_summary(found):
    """The scan for a human."""
    s = STR[found["lang"]]
    out = [s["sum_title"].format(name=found["name"], head=found["head"][:7]),
           base_summary(found, s)] + lint_lines(found["lint"], s)
    if found["complexity"] is not None:
        out.append(s["sum_complexity"].format(n=len(found["complexity"])))
    out += [s["sum_todos"].format(n=len(found["todos"])),
            s["sum_items"].format(open=len(found["open"]), ignored=len(found["ignored"]))]
    out += excluded_summary(found, s) + skipped_summary(found, s)
    return "\n".join(out + reading_summary(found, s) + unread_summary(found, s))


def lint_failure(lint):
    """The lines about a linter that failed without a position to show for it."""
    if not lint["tail"] and (lint["ok"] is not False or lint["hits"]):
        return []
    tail = lint["tail"].split("\n") if lint["tail"] else []
    return ["- Lint failed, positions could not be read. The end of its output:"] + ["  " + line for line in tail]


def signal_lines(found):
    """The findings in reviewable files per rule, with up to three places each, and what was not checked."""
    lint, failure = found["lint"], lint_failure(found["lint"])
    signals = (("Lint", lint["hits"], lint["ok"] is not None),
               ("Complexity", found["complexity"] or [], found["complexity"] is not None),
               ("TODO", found["todos"], True))
    code = set(reviewable(found["top"], {h["path"] for _, hits, _ in signals for h in hits}))
    out = []
    for title, hits, measured in signals:
        counts = rule_counts([h for h in hits if h["path"] in code])
        shown = "; ".join("%s x%d (%s)" % (c["rule"], c["count"], ", ".join(c["examples"])) for c in counts)
        if title == "Lint" and failure:
            out += (["- Lint: " + shown] if shown else []) + failure
        else:
            out.append("- %s: %s" % (title, shown or ("none" if measured else "not measured")))
    return out + ["- Not checked: " + line for line in skipped_lines(found, STR[found["lang"]])]


def target_line(found):
    """The change behind the ranges; none without ranges, or when the base is the empty tree and all is new."""
    top, base = found["top"], found["base"]
    paths = dict.fromkeys(r["path"] for r in found["ranges"])
    if not paths or base == empty_tree(top):
        return []
    return ["Target: changes since %s, uncommitted ones included    Diff command: git diff %s -- %s"
            % (base[:12], base, " ".join(map(shlex.quote, paths)))]


def brief_text(found, work):
    """The reviewer's brief: the format of reference/standalone.md and what to read, check and leave alone."""
    top = found["top"]
    read = {r["path"] for r in found["ranges"]}
    new = [path for path in new_files(top) if path in read]
    if found["home"]:
        checks = "Project profile: " + os.path.join(found["home"], ".the-factory", "PROJECT.md")
    else:
        checks = "Checks: " + ("; ".join("lint=" + c for c in found["lint"]["commands"]) or "none")
    out = ["Work file: " + work if work else "Standalone run. No Work file: reply with the full result.",
           "Language: " + found["lang"],
           "Repo: %s    Work dir: %s" % (found["name"], top)] + target_line(found)
    if new:
        out.append("New files: " + ", ".join(new))
    where = "`{path}` {function}"
    lists = (("Read only", ["- " + show_range(r) for r in found["ranges"]]),
             ("Open items", [("- {id} " + where + ", {kind}: {scenario}").format(**i) for i in found["open"]]),
             ("Ignored", [("- " + where + ", {kind}").format(**i) for i in found["ignored"]]),
             ("Signals", signal_lines(found)))
    out.append(checks)
    for title, lines in lists:
        out += ["", title + ":"] + (lines or ["- none"])
    return "\n".join(out) + "\n"


def titled(title, lines):
    """A part of the report, or nothing when it has no lines."""
    return ["", "## " + title] + lines if lines else []


def item_place(item):
    return "`{path}` {function}".format(**item)


def open_lines(outcome, severity, s):
    """The open items to show under one severity after the merge, the new ones first."""
    out = []
    for status in ("new", "still", "unchecked"):
        for item in outcome[status]:
            if shown_severity(item) != severity:
                continue
            label = s[status]
            if item["severity"] != severity:
                label += ", " + s["rep_ledger"].format(severity=item["severity"])
            out += ["- %s [%s] %s, %s" % (item["id"], label, item_place(item), item["kind"]),
                    "  " + s["rep_when"].format(text=item["scenario"])]
            if item.get("found"):
                out.append("  " + s["rep_found"].format(**item["found"]))
            if item["fix"]:
                out.append("  " + s["rep_fix"].format(text=item["fix"]))
    return out


def dropped_line(entry):
    """A finding, or a range the reviewer did not read, whose file is unknown."""
    if "start" in entry:
        return "- " + show_range(entry)
    return "- %s %s, %s: %s" % (entry["severity"], item_place(entry), entry["kind"], entry["scenario"])


def suggestion_lines(top, suggestions, s):
    out = ["- %s: %s" % (item_place(dict(i, path=repo_path(top, i["path"]) or i["path"])), i["suggestion"])
           for i in suggestions[:MAX_SUGGESTIONS]]
    more = len(suggestions) - MAX_SUGGESTIONS
    return out + ([s["rep_more"].format(n=more)] if more > 0 else [])


def report_lint(lint, s):
    out = lint_lines(lint, s)
    if lint["hits"] and lint["tail"]:  # one linter found something, another one failed
        out.append(s["sum_lint_failed"].format(last=lint["tail"].split("\n")[-1]))
    return out


def render(scanned, outcome, suggestions, cost, lang):
    """The report of one check for a human."""
    s = STR[lang]
    counts = {k: len(outcome[k]) for k in ("new", "still", "unchecked", "resolved", "ignored")}
    out = [s["sum_title"].format(name=scanned["name"], head=scanned["head"][:7]), s["rep_summary"].format(**counts)]
    if outcome["overflow"]:
        out.append(s["rep_overflow"].format(n=len(outcome["overflow"]), limit=MAX_OPEN))
    for severity in SEVERITIES:
        out += titled(s[severity], open_lines(outcome, severity, s))
    out += titled(s["rep_resolved"], ["- %s %s, %s: %s" % (i["id"], item_place(i), i["kind"], i["evidence"])
                                      for i in outcome["resolved"]])
    out += titled(s["rep_gone"], ["- %s %s, %s" % (i["id"], item_place(i), i["kind"]) for i in outcome["gone"]])
    out += titled(s["rep_ignored_gone"], ["- %s %s, %s: %s" % (i["id"], item_place(i), i["kind"], i["reason"])
                                          for i in outcome["ignored_gone"]])
    out += titled(s["rep_dropped"].format(n=len(outcome["dropped"])), list(map(dropped_line, outcome["dropped"])))
    out += titled(s["rep_suggestions"], suggestion_lines(scanned["top"], suggestions, s))
    for lines in (report_lint(scanned["lint"], s), excluded_summary(scanned, s), skipped_summary(scanned, s),
                  unread_summary(dict(scanned, unread=outcome["unread"]), s), [s["rep_cost"].format(cost=cost)]):
        out += [""] + lines if lines else []
    if scanned["lint"]["source"] == "fallback":
        out += ["", s["rep_lint_hint"]]
    return "\n".join(out)


def agent_cost(work, session, s):
    """What the reviewer cost, as text: the pane `session`'s, else that of this session's subagent that names `work`.
    A cost that cannot be told must not stop the save."""
    try:
        if session:
            transcript = usage.session_transcript(session)
        else:
            transcript = usage.subagent_transcript(os.environ["CLAUDE_CODE_SESSION_ID"], "health-reviewer", work, ())
        run = usage.measure(transcript)
        if session and run["reported_cost_usd"] is not None:  # Claude Code's own total for an ended session is exact
            return usage.money(run["reported_cost_usd"])
        if run["cost_usd"] is None:
            return s["cost_unknown"]
        cost = usage.money(run["cost_usd"])
        return s["cost_partial"].format(cost=cost) if run["unpriced_replies"] else cost
    except Exception:  # no transcript, or one in a form usage.py does not know
        return s["cost_unknown"]


# Commands

def write_text(path, text):
    with open(path, "w", encoding="utf-8") as f:
        f.write(text)


def cmd_scan(a):
    found = scan(git(a.repo, "rev-parse", "--show-toplevel"), a.lang)
    if a.out:
        write_text(a.out, json.dumps(found, ensure_ascii=False, indent=1) + "\n")
    if a.brief and not nothing_to_look_at(found):
        write_text(a.brief, brief_text(found, a.work))
    print(scan_summary(found))


def with_home(a):
    """The repository's folder, its home and its profile, for the commands that write the ledger."""
    top = git(a.repo, "rev-parse", "--show-toplevel")
    home = find_home(top)
    if home is None:
        raise HealthError(STR[a.lang]["no_home"])
    return top, home, profile(home, top)


def read_scan(path, top, s):
    """The JSON `scan --out` wrote for the repository at `top`."""
    try:
        with open(path, encoding="utf-8") as f:
            found = json.load(f)
    except (OSError, ValueError):
        found = None
    if not isinstance(found, dict) or not SCAN_KEYS <= found.keys() or found["top"] != top:
        raise HealthError(s["bad_scan"].format(path=path, top=top))
    return found


def cmd_save(a):
    top, home, repo = with_home(a)
    name, lang, s = repo["name"], repo["lang"], STR[repo["lang"]]
    found = dict(read_scan(a.scan, top, s), home=home)
    with open(a.work, encoding="utf-8", errors="replace") as f:
        text = f.read()
    try:
        result = parse_result(text)
        cost = agent_cost(a.work, a.session, s)
        section, outcome = merge(load_section(home, name), found, result, date.today().isoformat())
    except ResultError as e:
        why = ": ".join(filter(None, (s[e.what], e.detail)))
        raise HealthError(s["bad_result"].format(path=a.work, why=why))
    section.cost = cost
    report = render(found, outcome, result["suggestions"], cost, lang)
    store_section(home, name, section, lang)
    print(report)


def cmd_ignore(a):
    _, home, repo = with_home(a)
    s = STR[repo["lang"]]
    if not a.reason.strip():
        raise HealthError(s["need_reason"])
    section = load_section(home, repo["name"])
    item = next((i for i in section.open if i["id"] == a.id), None)
    if item is None:
        raise HealthError(s["unknown_id"].format(id=a.id, name=repo["name"]))
    section.open.remove(item)
    section.ignored.append(dict({k: item[k] for k in ("id", "path", "function", "kind", "source")}, reason=a.reason))
    store_section(home, repo["name"], section, repo["lang"])
    print(s["moved"].format(id=a.id, name=repo["name"]))


def stop(*_):
    """End on SIGTERM as an exception does, so that run_command kills the linter and temporary files are removed."""
    sys.exit(128 + signal.SIGTERM)


def main(argv=None):
    signal.signal(signal.SIGTERM, stop)
    p = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    sub = p.add_subparsers(dest="cmd", required=True)
    q = sub.add_parser("scan")
    q.set_defaults(run=cmd_scan)
    q.add_argument("repo")
    q.add_argument("--out")
    q.add_argument("--brief")
    q.add_argument("--work")
    q.add_argument("--lang", choices=sorted(STR), default="en")
    q = sub.add_parser("save")
    q.set_defaults(run=cmd_save)
    q.add_argument("repo")
    q.add_argument("--scan", required=True)
    q.add_argument("--work", required=True)
    q.add_argument("--session")
    q.add_argument("--lang", choices=sorted(STR), default="en")
    q = sub.add_parser("ignore")
    q.set_defaults(run=cmd_ignore)
    q.add_argument("repo")
    q.add_argument("id")
    q.add_argument("--reason", required=True)
    q.add_argument("--lang", choices=sorted(STR), default="en")
    a = p.parse_args(argv)
    try:
        a.run(a)
    except (HealthError, OSError) as e:
        print(e, file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()
