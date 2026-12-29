#!/usr/bin/env python3
"""The codebase health check of /the-factory:check-health and its ledger, `<home>/.the-factory/HEALTH.md`.

    health.py scan <repo> [--dir <d>] [--move-leftover] [--lang en|ko]
    health.py next <repo> [--dir <d>] [--lang en|ko]
    health.py take <repo> <id>[=<session uuid>] ... [--dir <d>] [--lang en|ko]
    health.py take <repo> --give-up <id>[=<session uuid>] [--dir <d>] [--lang en|ko]
    health.py save <repo> [--dir <d>] [--lang en|ko]
    health.py ignore <repo> <ID> --reason <text> [--dir <d>] [--lang en|ko]

A check is `scan`, then `next` and `take` in turns until `next` says it is done, then `save`.
`scan` lints, computes the checks that need no agent, finds what has to be read again and prints a summary. Files that
an earlier check left in the work folder are named first, `LEFTOVER <n>` and a line for each; `--move-leftover` moves
them aside. Without a home and without `--dir` it writes nothing.
`next` writes the briefs of the tasks that can be done now and prints them as one line of JSON. Tasks that are out come
again until they are taken.
`take` moves the work files of finished tasks into the state of the check. One that breaks its format changes nothing:
`<work file>: <reason>` on stderr, exit 1. `--give-up` notes that a task has failed. The uuid is the agent's own session
when it ran in a rex pane; without it the cost is that of this session's health-reviewer that names the work file.
`save` merges the check into the ledger as it is now, prints the report and removes the work folder.
`ignore` moves an open item of the repository at <repo> to its ignored list.

The ledger holds one `## <name>` section per repository; only that section is rewritten. The map, the summaries and the
state are in `health/<name>/` beside it, briefs and work files in `work/health-<name>/`. `--dir` is a folder that stands
for `.the-factory` where there is no home. A file that cannot be read is left as it is. No file of the repository is
changed. The name is the one in PROJECT.md's Repos table, else the path of the main worktree from the home.
`--lang` is for messages when no factory home is found; otherwise PROJECT.md's `language` is used.
Standard library only. Exits 1 with a message on stderr when it could not do what was asked.
"""
import argparse
import collections
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import tempfile
from dataclasses import dataclass, field
from datetime import date, datetime

import health_run
import usage
from health_base import (HealthError, ResultError, file_hash, git, is_scratch, listed_files, nul_list, pipe_rows,
                         read_lines, repo_path, write_atomic)
from health_checks import (CHURN_DAYS, MAX_LINT_RULES, MAX_PATHS, clipped, cycle_items, lint_items,
                           long_function_items, not_checked)
from health_map import assign, candidates, parse_map, stale
from health_run import KINDS, SEVERITIES, function_name
from health_units import JS_SUFFIXES, by_number, file_edges

# Constants and strings

MAX_SUGGESTIONS = 3
REPORT_ITEMS = 10  # open items shown in the report; the ledger has them all
LINT_TIMEOUT = 120
TAIL_LINES = 20
FIXTURE_DIRS = {"fixtures", "mock"}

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

# What the commands after `scan` need of the JSON it wrote.
SCAN_KEYS = {"top", "head", "lint", "rules_left", "items", "unparsed", "open"}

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
        "no_commits": "{top}: no commits yet, nothing to check.",
        "sum_title": "{name}, commit {head}",
        "sum_lint_none": "Lint: not checked",
        "sum_lint_ok": "Lint: passed",
        "sum_lint_failed": "Lint: failed, positions could not be read: {last}",
        "sum_lint_changed": "The linter changed files in the repository",
        "sum_items": "Open items: {open}, ignored: {ignored}",
        "P0": "P0, now",
        "P1": "P1, this week",
        "P2": "P2, when you touch it",
        "new": "new",
        "still": "still there",
        "unchecked": "not checked this time",
        "rep_summary": "New {new}, still there {still}, not checked this time {unchecked}, resolved {resolved}, "
                       "ignored {ignored}",
        "rep_resolved": "Resolved",
        "rep_gone": "Location is gone",
        "rep_suggestions": "Suggestions (not kept in the ledger)",
        "rep_more": "- Left out: {n} more",
        "rep_lint_hint": "Lint used ruff's bug rules because the repository sets up no linter. To use your own "
                         "command, write it in the lint column of the Repos table in PROJECT.md",
        "cost_unknown": "unknown",
        "cost_partial": "at least {cost}",
        "shared": "{path}: this is the record of another repository, {other}. Give {name} a name of its own in the "
                  "Repos table of PROJECT.md; nothing was written",
        "no_scan": "{path}: no usable scan of {top}. Run `health.py scan` first; nothing was written",
        "no_map": "{name}: the map of the project could not be made, so nothing was reviewed. Run the check again to "
                  "try once more; nothing was written",
        "unfinished": "{name}: the check is not finished. Still to do: {tasks}. Nothing was written",
        "sum_lint_hits": "Lint: {n} findings ({rules})",
        "sum_more_rules": "and {n} more rules",
        "sum_map_none": "Map: none yet. A check makes it first",
        "sum_map_current": "Map: fits the code ({path})",
        "sum_map_stale": "Map: must be updated",
        "sum_units": "Review units: {total}, to be read: {due}",
        "sum_plan": "Estimate for them: {reads} reads, ${low:.2f} to ${high:.2f}",
        "sum_no_units": "Review units: none yet. They follow from the map",
        "sum_resume": "A check was cut off here and goes on: {done} tasks over, {out} waiting for their result",
        "sum_long": "Long functions: {n}",
        "sum_cycles": "Areas that import each other: {n} rings",
        "sum_no_cycles": "Areas that import each other: not counted, this needs a map that fits the code",
        "sum_skipped": "Not checked:",
        "cov_all": "Covered: all of the code ({total} units) was read once, and {twice} of the units twice or more.",
        "cov_part": "Covered: {done} of {total} units were read once, and {twice} of these twice or more.",
        "cov_none": "Covered: the map has no code to review.",
        "cov_confirmed": "         Only findings that were confirmed are listed. Candidates refuted: {n}.",
        "cov_quiet": "Nothing had to be read again, so no agent ran. This is the result of the last check.",
        "rep_nothing": "No confirmed findings in what was covered",
        "rep_problem": "Problem: {text}",
        "rep_fix": "Fix: {text}",
        "rep_seen": "Seen at: {places}",
        "rep_seen_part": "Seen at: {places} ({n} places in all)",
        "rep_others": "And {n} more, in {path}",
        "rep_ignored_gone": "Removed from the ignored items: no longer there",
        "rep_rules": "Lint rules without an item of their own, since others have more findings: {n}",
        "tgt_code": "Looked at: {areas} areas ({files} files), {settings} project settings files",
        "tgt_excluded": "Not looked at: {paths} ({why}), {files} files",
        "tgt_excluded_more": "Not looked at: {paths} ({why}) and {n} more places, {files} files",
        "tgt_map": "Map: {path}",
        "fail_map": "The map could not be updated; the old one was used",
        "fail_unit": "Unit {unit}: its first read failed, so it was not reviewed",
        "fail_read": "Unit {unit}: read {n} failed. The next check reads the unit again",
        "fail_verify": "Unit {unit}: findings could not be confirmed, {n} of them are left out. The next check reads "
                       "the unit again",
        "fail_link": "Unit {unit}: its use of other units could not be checked. The next check reads the unit again",
        "left_files": "Files not read in full: {n}, {paths}",
        "left_tests": "Files in test areas: {n}. They are not reviewed on their own; reviewers open them when they "
                      "need to",
        "left_note": "Note on the map that no row could be found for: {text}",
        "left_row": "Written for the map but not taken, since the update was not about it: {text}",
        "left_to_fix": "Said by the agent that made the map: {text}",
        "left_line": "Note on the map that came after its last update: {text}",
        "not_tests": "Tests were not run",
        "not_dependencies": "Dependencies were not looked up for known vulnerabilities",
        "rep_cost": "Agent cost: {cost} ({parts}). The main session's own share is not included",
        "rep_cost_unknown": "Agent cost: {cost}",
        "rep_no_cost": "Agent cost: none, no agent ran",
        "rep_forgotten": "Nothing is remembered without a factory home: the next check costs the same again. "
                         "/the-factory:init changes that",
        "map": "map",
        "unit": "reads of units",
        "verify": "confirmation",
        "link": "use of other units",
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
        "no_commits": "{top}: 커밋이 없어 점검할 것이 없습니다.",
        "sum_title": "{name}, 커밋 {head}",
        "sum_lint_none": "린트: 검사 안 함",
        "sum_lint_ok": "린트: 통과",
        "sum_lint_failed": "린트: 실패, 위치를 읽지 못함: {last}",
        "sum_lint_changed": "린터가 저장소의 파일을 바꿨습니다",
        "sum_items": "열린 항목: {open}개, 무시한 항목: {ignored}개",
        "P0": "P0 지금",
        "P1": "P1 이번 주",
        "P2": "P2 만질 때",
        "new": "새로 생김",
        "still": "아직 있음",
        "unchecked": "이번에 확인 안 함",
        "rep_summary": "새로 생김 {new}개, 아직 있음 {still}개, 이번에 확인 안 함 {unchecked}개, 해결됨 {resolved}개, "
                       "무시 {ignored}개",
        "rep_resolved": "해결됨",
        "rep_gone": "위치가 없어짐",
        "rep_suggestions": "개선 제안 (장부에 적지 않음)",
        "rep_more": "- 싣지 않은 제안: {n}개",
        "rep_lint_hint": "저장소에 린터 설정이 없어 ruff의 버그 규칙으로 검사했습니다. 쓰는 명령이 있으면 PROJECT.md "
                         "저장소 표의 lint 칸에 적으세요",
        "cost_unknown": "알 수 없음",
        "cost_partial": "{cost} 이상",
        "shared": "{path}: 다른 저장소 {other}의 기록입니다. PROJECT.md 저장소 표에서 {name}에 겹치지 않는 이름을 "
                  "주세요. 아무것도 쓰지 않았습니다",
        "no_scan": "{path}: {top}의 scan 결과가 없거나 읽을 수 없습니다. 먼저 `health.py scan`을 실행하세요. 아무것도 "
                   "쓰지 않았습니다",
        "no_map": "{name}: 프로젝트 지도를 만들지 못해 아무것도 검토하지 못했습니다. 점검을 다시 실행하면 한 번 더 "
                  "시도합니다. 아무것도 쓰지 않았습니다",
        "unfinished": "{name}: 점검이 아직 끝나지 않았습니다. 남은 작업: {tasks}. 아무것도 쓰지 않았습니다",
        "sum_lint_hits": "린트: 지적 {n}개 ({rules})",
        "sum_more_rules": "그 밖의 규칙 {n}개",
        "sum_map_none": "지도: 아직 없음. 점검하면 먼저 만듭니다",
        "sum_map_current": "지도: 코드와 맞음 ({path})",
        "sum_map_stale": "지도: 고쳐야 함",
        "sum_units": "묶음: {total}개, 검토가 필요한 묶음: {due}개",
        "sum_plan": "그 예상: 읽기 {reads}번, ${low:.2f}~${high:.2f}",
        "sum_no_units": "묶음: 아직 없음. 지도를 만든 뒤에 나눕니다",
        "sum_resume": "중간에 끊긴 점검을 이어 합니다. 끝난 작업: {done}개, 결과를 기다리는 작업: {out}개",
        "sum_long": "긴 함수: {n}개",
        "sum_cycles": "서로 import하는 영역의 고리: {n}개",
        "sum_no_cycles": "서로 import하는 영역의 고리: 세지 않음. 코드와 맞는 지도가 있어야 합니다",
        "sum_skipped": "검사 안 한 것:",
        "cov_all": "본 범위: 코드 전체(묶음 {total}개)를 한 번 읽었고, 그중 {twice}개는 두 번 이상 읽었습니다.",
        "cov_part": "본 범위: 묶음 {total}개 중 {done}개를 한 번 읽었고, 그중 {twice}개는 두 번 이상 읽었습니다.",
        "cov_none": "본 범위: 지도에 검토할 코드가 없습니다.",
        "cov_confirmed": "         확인을 통과한 지적만 실었습니다. 확인에서 기각된 후보 {n}개.",
        "cov_quiet": "다시 읽을 것이 없어 에이전트를 띄우지 않았습니다. 지난 점검의 결과입니다.",
        "rep_nothing": "본 범위에서 확인된 지적 없음",
        "rep_problem": "문제: {text}",
        "rep_fix": "고칠 방향: {text}",
        "rep_seen": "근거: {places}",
        "rep_seen_part": "근거: {places} (모두 {n}곳)",
        "rep_others": "외 {n}개. 전체는 {path}에 있습니다",
        "rep_ignored_gone": "무시한 항목에서 지움: 이제 코드에 없음",
        "rep_rules": "지적이 더 많은 규칙에 밀려 항목으로 올리지 않은 린트 규칙: {n}개",
        "tgt_code": "대상: 영역 {areas}개(파일 {files}개), 프로젝트 설정 {settings}개",
        "tgt_excluded": "보지 않는 것: {paths} ({why}), 파일 {files}개",
        "tgt_excluded_more": "보지 않는 것: {paths} ({why}) 외 {n}곳, 파일 {files}개",
        "tgt_map": "지도: {path}",
        "fail_map": "지도를 고치지 못해 이전 지도를 그대로 썼습니다",
        "fail_unit": "묶음 {unit}: 첫 읽기가 실패해 검토하지 못했습니다",
        "fail_read": "묶음 {unit}: {n}번째 읽기가 실패했습니다. 다음 점검에서 이 묶음을 다시 읽습니다",
        "fail_verify": "묶음 {unit}: 지적을 확인하지 못해 {n}개를 싣지 않았습니다. 다음 점검에서 이 묶음을 다시 읽습니다",
        "fail_link": "묶음 {unit}: 다른 묶음을 쓰는 곳을 확인하지 못했습니다. 다음 점검에서 이 묶음을 다시 읽습니다",
        "left_files": "끝까지 읽지 못한 파일: {n}개, {paths}",
        "left_tests": "테스트 영역의 파일: {n}개. 따로 검토하지 않고, 코드를 검토할 때 필요하면 찾아 읽습니다",
        "left_note": "지도에서 해당하는 줄을 찾지 못한 메모: {text}",
        "left_row": "지도에 쓰였지만 이번에 고칠 것과 상관없어 넣지 않은 줄: {text}",
        "left_to_fix": "지도를 만든 에이전트가 남긴 말: {text}",
        "left_line": "지도를 마지막으로 고친 뒤에 나온 메모: {text}",
        "not_tests": "테스트를 실행하지 않았습니다",
        "not_dependencies": "의존성의 알려진 취약점을 조회하지 않았습니다",
        "rep_cost": "에이전트 비용: {cost} ({parts}). 메인 세션 몫은 빠져 있습니다",
        "rep_cost_unknown": "에이전트 비용: {cost}",
        "rep_no_cost": "에이전트 비용: 없음. 에이전트를 띄우지 않았습니다",
        "rep_forgotten": "팩토리 홈이 없어 아무것도 기억하지 않습니다. 다시 점검하면 같은 비용이 듭니다. "
                         "/the-factory:init을 실행하면 기억합니다",
        "map": "지도",
        "unit": "묶음 읽기",
        "verify": "지적 확인",
        "link": "다른 묶음과의 연결 확인",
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
    `files` are the relative paths of the tracked and new files. `read` has the commands whose outcome could be read."""
    result = {"source": "none", "commands": [], "ok": None, "hits": [], "tail": "", "skipped": [],
              "changed_files": False, "read": []}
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
        result["hits"] += [dict(hit, command=shown) for hit in got["hits"]]
        if got["ok"] or got["hits"]:
            result["read"].append(shown)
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


def rule_counts(hits):
    """Findings per rule, the most frequent first, each with up to three places."""
    places = collections.defaultdict(list)
    for h in hits:
        places[h["rule"]].append("%s:%d" % (h["path"], h["line"]))
    return [{"rule": rule, "count": len(at), "examples": at[:3]}
            for rule, at in sorted(places.items(), key=lambda entry: -len(entry[1]))]


# Git history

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


def commit_counts(top):
    """How many commits touched each path in the churn window."""
    return collections.Counter(nul_list(git(top, "log", "--since=%d.days" % CHURN_DAYS, "--name-only", "-z",
                                            "--format=", "--no-show-signature", "--no-renames", "HEAD")))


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


# One check

@dataclass
class Place:
    """The repository of a command and where its records are."""
    top: str
    name: str
    lint: "str | None"  # the command in the profile
    lang: str
    home: "str | None"
    root: "str | None"  # the home or the `--dir` folder, None without either

    @property
    def base(self):
        return os.path.dirname(ledger_path(self.root))

    @property
    def folder(self):
        return os.path.join(self.base, "health", self.name.replace("/", "-"))

    @property
    def work(self):
        return os.path.join(self.base, "work", "health-" + self.name.replace("/", "-"))


def find_place(a, needs_root=True):
    top = git(a.repo, "rev-parse", "--show-toplevel")
    home = find_home(top)
    repo = profile(home, top)
    lang = repo["lang"] if home else a.lang
    root = os.path.abspath(a.dir) if a.dir else home and os.path.abspath(home)
    if needs_root and not root:
        raise HealthError(STR[lang]["no_home"])
    return Place(top, repo["name"], repo["lint"], lang, home, root)


def load_map(place):
    """The map, or None when there is none yet."""
    path = os.path.join(place.folder, "map.md")
    try:
        with open(path, encoding="utf-8") as f:
            return parse_map(f.read())
    except FileNotFoundError:
        return None
    except UnicodeDecodeError:
        raise HealthError(STR[place.lang]["not_utf8"].format(path=path))
    except HealthError as e:  # it names `map.md` and the line
        raise HealthError(os.path.join(place.folder, str(e)))


def open_check(place, found):
    """The check of the repository as it is on disk. `found` is what `scan` found, of which `head` is always there."""
    state, name = health_run.load_state(place.folder, place.lang), place.name
    if (state.get("name") or name) != name:  # `a/b` and `a-b` have one folder
        raise HealthError(STR[place.lang]["shared"].format(path=place.folder, other=state["name"], name=name))
    state["name"] = name
    checks = {"lint": found.get("lint"), "long": [i for i in found.get("items", ()) if i["source"] == "complexity"]}
    ctx = health_run.Ctx(place.top, name, place.lang, place.folder, place.work, state, load_map(place),
                         load_section(place.root, name), found["head"], checks)
    ctx.stale = stale_reasons(ctx)
    return ctx


def stale_reasons(ctx, lang="en"):
    """Why the map must be updated; those in the state's briefs are in English."""
    return stale(ctx.map, candidates(ctx.top), ctx.top, ctx.state["setting_hashes"], lang) if ctx.map else []


def scan_path(place):
    return os.path.join(place.work, "scan.json")


def read_scan(place):
    """What `scan` found for this check."""
    path = scan_path(place)
    try:
        with open(path, encoding="utf-8") as f:
            found = json.load(f)
    except (OSError, ValueError):
        found = None
    if not isinstance(found, dict) or not SCAN_KEYS <= found.keys() or found["top"] != place.top:
        raise HealthError(STR[place.lang]["no_scan"].format(path=path, top=place.top))
    return found


# What the script computes

def compute(place, section, head):
    """The result of `scan`, which `save` reads again: the lint result, the items that need no map, the Python files
    that could not be parsed, and what the ledger's open items were about."""
    lint = run_lint(place.top, place.lint, listed_files(place.top))
    known = {i["function"] for i in section.open + section.ignored if i["source"] == "lint"}
    items, rules_left = lint_items(place.top, lint, place.lang, known)
    long, unparsed = long_function_items(place.top, candidates(place.top), commit_counts(place.top), place.lang)
    return {"top": place.top, "head": head, "lint": lint, "rules_left": rules_left, "items": items + long,
            "unparsed": unparsed, "open": {i["id"]: list(item_key(i)) for i in section.open}}


def add_map_checks(ctx, found):
    """`found` with what the map adds: the areas that import each other, and no files that are not looked at. It is not
    part of `scan`, since the first map comes later. `cycles` says whether the rings were computed."""
    paths = candidates(ctx.top)
    places = assign(ctx.map, paths)
    items = [i for i in found["items"] if places.get(i["path"], ("", ""))[0] != "excluded"]
    if not ctx.stale:
        edges = file_edges(ctx.top, [path for path in paths if places[path][0] == "area"])
        items += cycle_items(ctx.map, places, edges, ctx.lang)
    unparsed = [path for path in found["unparsed"] if places.get(path, ("", ""))[0] != "excluded"]
    return dict(found, items=items, unparsed=unparsed, cycles=not ctx.stale, paths=paths, places=places)


def could_tell(item, found):
    """Whether the check that makes such an item ran, so that the item is gone when the check did not find it."""
    lint = found["lint"]
    if item["source"] == "lint":
        whole = bool(lint["commands"]) and lint["read"] == lint["commands"] and not lint["skipped"]
        return whole or item.get("rerun") in lint["read"]
    return found["cycles"] if item["source"] == "cycle" else item["path"] not in found["unparsed"]


# Merging a check into the ledger

def item_key(item):
    """What makes two items the same one."""
    if item["source"] != "review":
        return item["source"], item["path"], one_line(item["function"].replace("`", ""))
    return item["path"], function_name(item["function"]), item["kind"]


def rank(item):
    return item["severity"], item["since"], int(item["id"][1:])


def is_quiet(state):
    """Whether no agent had anything to do in this check."""
    return all(task["status"] == "pending" for task in state["tasks"].values())


def confirmed_findings(state):
    """item_key -> the item a confirmed candidate makes; of those that say the same, the gravest."""
    out = {}
    for name in sorted(state["candidates"], key=by_number):
        c = state["candidates"][name]
        if c["verdict"] != "confirmed":
            continue
        item = {"severity": c["severity"], "title": c["title"], "path": c["path"], "function": c["function"],
                "kind": c["kind"], "source": "review", "problem": c["scenario"], "fix": c["fix"],
                "evidence": [dict(e, code=clipped(e["code"])) for e in c["evidence"]],
                "evidence_total": len(c["evidence"]), "rerun": ""}
        key = item_key(item)
        if key not in out or item["severity"] < out[key]["severity"]:
            out[key] = item
    return out


def answer_for(ctx, found, item):
    """The answer about an open item, None when nobody was asked or a person has pointed the item elsewhere since the
    scan."""
    asked = found["open"].get(item["id"])
    return None if asked and asked != list(item_key(item)) else ctx.state["answers"].get(item["id"])


def judge_review(ctx, found, item, finding, removed):
    """(what became of an open item that a reviewer found, the item as it is now, the evidence that it is resolved)"""
    answer = answer_for(ctx, found, item)
    if not repo_path(ctx.top, item["path"]):
        return ("gone" if item in removed else "unchecked"), item, ""
    if finding:  # it counts more than any answer
        new = {key: finding[key] for key in ("problem", "fix", "evidence", "evidence_total")}
        severity = min(item["severity"], finding["severity"])
        return "still", dict(item, severity=severity, checks=item["checks"] + 1, **new), ""
    if answer is None:
        read = ctx.state["files"].get(item["path"], {}).get("hash")
        return ("still" if read else "unchecked"), item, ""
    if answer["answer"] == "resolved" and answer["verdict"] == "confirmed":
        return "resolved", item, answer["evidence"]
    return ("still" if answer["answer"] == "still" else "unchecked"), dict(item, checks=item["checks"] + 1), ""


def judge_computed(ctx, found, item, now, quiet):
    """The same for an item of a check that the script computes; `now` is what it found this time."""
    if now is None:
        return ("resolved" if could_tell(item, found) else "unchecked"), item, ""
    new = dict(item, **{key: now[key] for key in ("title", "problem", "fix", "evidence", "evidence_total", "rerun")})
    if quiet:
        # The problem tells how often the file changed lately, which depends on the day.
        old, fresh = ([i["title"]] + detail_lines(dict(i, problem=""), STR[ctx.lang]) for i in (item, new))
        return "still", item if old == fresh else new, ""
    return "still", dict(new, checks=item["checks"] + 1), ""


def merge(ctx, found, today):
    """(the open items, the ignored items, what became of every item) after this check. The ledger in `ctx` is the one
    of now, which a person may have changed since the scan."""
    section, quiet = ctx.section, is_quiet(ctx.state)
    reviews, computed = confirmed_findings(ctx.state), {item_key(i): i for i in found["items"]}
    removed = seen_removals(ctx.top, section.commit, found["head"],
                            [i for i in section.open + section.ignored if i["source"] == "review"])
    outcome = {"new": [], "still": [], "unchecked": [], "resolved": [], "gone": [], "ignored_gone": []}
    ignored = []
    for item in section.open:
        key = item_key(item)
        status, item, evidence = (judge_review(ctx, found, item, reviews.get(key), removed)
                                  if item["source"] == "review" else
                                  judge_computed(ctx, found, item, computed.get(key), quiet))
        outcome[status].append(dict(item, answer=evidence) if status == "resolved" else item)
    for item in section.ignored:
        gone = (item in removed if item["source"] == "review" else
                item_key(item) not in computed and could_tell(item, found))
        (outcome["ignored_gone"] if gone else ignored).append(item)
    # an open item of the scan that the ledger no longer has was ignored or deleted by a person since
    known = {item_key(i) for i in section.open + section.ignored} | {tuple(key) for key in found["open"].values()}
    fresh = [i for key, i in {**reviews, **computed}.items() if key not in known]
    fresh.sort(key=lambda i: i["severity"])
    outcome["new"] = [dict(i, id="H%d" % n, since=today, checks=1) for n, i in enumerate(fresh, past_ids(section))]
    kept = sorted(outcome["new"] + outcome["still"] + outcome["unchecked"], key=rank)
    return kept, ignored, dict(outcome, ignored=ignored)


def unread_files(ctx, found, covered):
    """The files that nobody read in full, by the state before `close_check`. When no agent ran these are the ones of
    the last check that are still there."""
    if is_quiet(ctx.state):
        return [path for path in ctx.state.get("unread", ()) if path in ctx.state["files"]]
    out = set(covered["files_unread"]).union(*(health_run.changed_files(ctx, unit) for unit in covered["failed"]
                                               if unit in ctx.state["units"]))
    return sorted(out | set(found["paths"]) - found["places"].keys())


def merged_section(ctx, found, kept, ignored, unread, covered, cost, today):
    """The ledger's section after the check. When no agent ran, the check it tells of is still the last one."""
    old = ctx.section
    status = str(len(unread)) if unread else "" if covered["failed"] else "0"
    section = Section(old.commit, old.date, old.cost, past_ids(old), status, kept, ignored)
    section.next_id = past_ids(section)
    if not (is_quiet(ctx.state) and old.date):
        section.commit, section.date, section.cost = found["head"][:7], today, cost
    return section


def note_evidence(ctx, kept, outcome):
    """Notes the content of the files that an item has evidence in besides its own. When one changes, a `link` task asks
    about the item again. Until somebody has answered, the content of before stays."""
    old, new = ctx.state["evidence_files"], {i["id"] for i in outcome["new"]}
    findings = confirmed_findings(ctx.state)
    ctx.state["evidence_files"] = files = {}
    for item in kept:
        name = item["id"]
        if item["source"] != "review":
            continue
        answer = ctx.state["answers"].get(name, {"answer": ""})["answer"]
        if name in new or item_key(item) in findings or answer in ("still", "resolved"):
            others = dict.fromkeys(e["path"] for e in item["evidence"] if e["path"] != item["path"])
            files[name] = {path: file_hash(os.path.join(ctx.top, path)) or "" for path in others}
        elif name in old:
            files[name] = old[name]


# Reports

def lint_summary(lint, s):
    if lint["hits"]:
        counts = rule_counts(lint["hits"])
        rules = ["%s %d" % (r["rule"], r["count"]) for r in counts[:MAX_LINT_RULES]]
        if len(counts) > MAX_LINT_RULES:
            rules.append(s["sum_more_rules"].format(n=len(counts) - MAX_LINT_RULES))
        return s["sum_lint_hits"].format(n=len(lint["hits"]), rules=", ".join(rules))
    if lint["ok"] is None:
        return s["sum_lint_none"]
    return s["sum_lint_ok"] if lint["ok"] else s["sum_lint_failed"].format(last=lint["tail"].split("\n")[-1])


def lint_lines(lint, s):
    out = [lint_summary(lint, s)]
    if lint["hits"] and lint["tail"]:  # one linter found something, another one failed
        out.append(s["sum_lint_failed"].format(last=lint["tail"].split("\n")[-1]))
    return out + ([s["sum_lint_changed"]] if lint["changed_files"] else [])


def skipped_lint(lint, s):
    return [": ".join(filter(None, (s[e["what"]], e["detail"]))) for e in lint["skipped"]]


def bulleted(title, lines):
    return [title] + ["- " + one_line(line) for line in lines] if lines else []


def paths_text(paths):
    more = len(paths) - MAX_PATHS
    return ", ".join(paths[:MAX_PATHS]) + (" (+%d)" % more if more > 0 else "")


def map_place(place):
    path = os.path.join(place.folder, "map.md")
    return os.path.relpath(path, place.home) if place.root == place.home else path


def map_summary(place, ctx, s):
    """The state of the map and of the units, for `scan`."""
    if ctx is None or ctx.map is None:
        return [s["sum_map_none"], s["sum_no_units"]]
    out = [s["sum_map_current"].format(path=map_place(place))]
    if ctx.stale:
        reasons = stale_reasons(ctx, ctx.lang)
        out = bulleted(s["sum_map_stale"], reasons[:MAX_PATHS])
        if len(reasons) > MAX_PATHS:
            out.append("- (+%d)" % (len(reasons) - MAX_PATHS))
    units, plan = ctx.state["units"], health_run.plan(ctx)
    due = sum(health_run.is_waiting(ctx, unit) for unit in units)
    out.append(s["sum_units"].format(total=len(units), due=due))
    if plan["reads"]:
        out.append(s["sum_plan"].format(reads=plan["reads"], low=plan["cost_low"], high=plan["cost_high"]))
    return out


def scan_summary(place, ctx, found, section):
    """What `scan` found, for a person."""
    s = STR[place.lang]
    has_map = ctx is not None and ctx.map is not None
    if has_map:
        found = add_map_checks(ctx, found)
    out = [s["sum_title"].format(name=place.name, head=found["head"][:7])] + map_summary(place, ctx, s)
    statuses = [task["status"] for task in ctx.state["tasks"].values()] if ctx else []
    if set(statuses) - {"pending"}:
        out.append(s["sum_resume"].format(done=len(statuses) - statuses.count("out") - statuses.count("pending"),
                                          out=statuses.count("out")))
    count = collections.Counter(item["source"] for item in found["items"])
    out += lint_lines(found["lint"], s) + [s["sum_long"].format(n=count["complexity"])]
    out.append(s["sum_cycles"].format(n=count["cycle"]) if found.get("cycles") else s["sum_no_cycles"])
    out.append(s["sum_items"].format(open=len(section.open), ignored=len(section.ignored)))
    left = not_checked(ctx.map, found["places"], found["paths"], place.lang, found["unparsed"]) if has_map else []
    return "\n".join(out + bulleted(s["sum_skipped"], skipped_lint(found["lint"], s) + left))


def titled(title, lines):
    """A part of the report, or nothing when it has no lines."""
    return ["", "## " + title] + lines if lines else []


def item_place(item):
    return "`{path}` {function}".format(**item)


def coverage_lines(ctx, covered, unread, s):
    total = covered["units_total"]
    whole = not unread and not covered["failed"] and covered["units_done"] == total
    key = "cov_none" if not total else "cov_all" if whole else "cov_part"
    out = [s[key].format(total=total, done=covered["units_done"], twice=covered["units_twice"])]
    if is_quiet(ctx.state):
        return out + [s["cov_quiet"]]
    return out + [s["cov_confirmed"].format(n=covered["refuted"])]


def item_lines(label, item, s):
    out = ["- %s [%s] %s" % (item["id"], label, one_line(item["title"])),
           "  %s, %s, %s" % (item_place(item), item["kind"], item["source"])]
    if item["problem"].strip():
        out.append("  " + s["rep_problem"].format(text=one_line(item["problem"])))
    if item["fix"].strip():
        out.append("  " + s["rep_fix"].format(text=one_line(item["fix"])))
    if item["evidence"]:
        places = ", ".join("%s:%d" % (e["path"], e["line"]) for e in item["evidence"])
        key = "rep_seen_part" if item["evidence_total"] > len(item["evidence"]) else "rep_seen"
        out.append("  " + s[key].format(places=places, n=item["evidence_total"]))
    return out


def open_lines(place, outcome, s):
    """The first REPORT_ITEMS open items by severity, the new ones first, and how many more there are."""
    shown = sorted(((label, item) for label in ("new", "still", "unchecked") for item in outcome[label]),
                   key=lambda entry: entry[1]["severity"])
    out = []
    for severity in SEVERITIES:
        lines = [line for label, item in shown[:REPORT_ITEMS] if item["severity"] == severity
                 for line in item_lines(s[label], item, s)]
        out += titled(s[severity], lines)
    if len(shown) > REPORT_ITEMS:
        out += ["", s["rep_others"].format(n=len(shown) - REPORT_ITEMS, path=ledger_path(place.root))]
    return out or ["", s["rep_nothing"]]


def closed_lines(outcome, s):
    """The items that are no longer in the ledger."""
    out = titled(s["rep_resolved"], ["- %s %s, %s: %s" % (i["id"], item_place(i), i["kind"],
                                                         one_line(i["answer"] or i["title"]))
                                     for i in outcome["resolved"]])
    out += titled(s["rep_gone"], ["- %s %s, %s" % (i["id"], item_place(i), i["kind"]) for i in outcome["gone"]])
    return out + titled(s["rep_ignored_gone"], ["- %s %s, %s: %s" % (i["id"], item_place(i), i["kind"], i["reason"])
                                                for i in outcome["ignored_gone"]])


def suggestion_lines(suggestions, s):
    out = ["- %s: %s" % (item_place(i), one_line(i["suggestion"])) for i in suggestions[:MAX_SUGGESTIONS]]
    more = len(suggestions) - MAX_SUGGESTIONS
    return out + ([s["rep_more"].format(n=more)] if more > 0 else [])


def test_areas(ctx):
    return {row["name"] for row in ctx.map.areas if row["role"] == "test"}


def target_lines(place, ctx, found, s):
    """What the map has the check look at. Test areas are in no unit, so they are not counted here."""
    tests = test_areas(ctx)
    count = collections.Counter(kind if kind != "area" or name not in tests else "test"
                                for kind, name in found["places"].values())
    out = [s["tgt_code"].format(areas=len(ctx.map.areas) - len(tests), files=count["area"],
                                settings=count["settings"])]
    if ctx.map.excluded:
        first, more = ctx.map.excluded[0], len(ctx.map.excluded) - 1
        out.append(s["tgt_excluded_more" if more else "tgt_excluded"].format(
            paths=", ".join(first["paths"]), why=first["why"], n=more, files=count["excluded"]))
    return out + [s["tgt_map"].format(path=map_place(place))]


def failure_lines(ctx, covered, s):
    """The tasks that failed. A failed first read is in `covered`, a failed second try of it shows in the files."""
    state = ctx.state
    out = [s["fail_map"] if unit == "map" else s["fail_unit"].format(unit=unit) for unit in covered["failed"]]
    for name in sorted(state["tasks"], key=by_number):
        task = state["tasks"][name]
        if task["status"] != "failed" or task["replaced"]:
            continue
        if task["kind"] == "verify":
            out.append(s["fail_verify"].format(unit=task["unit"], n=len(task["candidates"])))
        elif task["kind"] == "link":
            out.append(s["fail_link"].format(unit=task["unit"]))
        elif task["why"] == "again":
            out.append(s["fail_read"].format(unit=task["unit"], n=task["read"]))
    return out


def not_checked_lines(ctx, found, covered, unread, s):
    """What the check could not do or does not do."""
    out = skipped_lint(found["lint"], s) + failure_lines(ctx, covered, s)
    if unread:
        out.append(s["left_files"].format(n=len(unread), paths=paths_text(unread)))
    out += not_checked(ctx.map, found["places"], found["paths"], ctx.lang, found["unparsed"])
    tests = test_areas(ctx)
    in_tests = sum(kind == "area" and name in tests for kind, name in found["places"].values())
    if in_tests:
        out.append(s["left_tests"].format(n=in_tests))
    if found["rules_left"]:
        out.append(s["rep_rules"].format(n=found["rules_left"]))
    out += [s["left_" + entry["what"]].format(text=entry["text"]) for entry in ctx.state["map_left"]]
    out += [s["left_line"].format(text=line) for name in sorted(ctx.state["tasks"], key=by_number)
            for line in ctx.state["tasks"][name].get("map_lines", ())]
    return out + [s["not_tests"], s["not_dependencies"]]


def cost_text(state, s):
    """What the agents of the check cost, "" when none ran."""
    total = sum(state["costs"].values())
    if not state.get("costs_partial"):
        return "" if is_quiet(state) else usage.money(total)
    return s["cost_partial"].format(cost=usage.money(total)) if total else s["cost_unknown"]


def cost_line(state, s):
    cost = cost_text(state, s)
    parts = ", ".join("%s %s" % (s[kind], usage.money(state["costs"][kind]))
                      for kind in ("map", "unit", "verify", "link") if state["costs"][kind])
    if not cost:
        return s["rep_no_cost"]
    return s["rep_cost" if parts else "rep_cost_unknown"].format(cost=cost, parts=parts)


def render(place, ctx, found, outcome, covered, unread):
    """The report of one check, for a person."""
    s = STR[place.lang]
    counts = {key: len(outcome[key]) for key in ("new", "still", "unchecked", "resolved", "ignored")}
    out = [s["sum_title"].format(name=place.name, head=found["head"][:7])] + coverage_lines(ctx, covered, unread, s)
    out += ["", s["rep_summary"].format(**counts)] + open_lines(place, outcome, s) + closed_lines(outcome, s)
    out += titled(s["rep_suggestions"], suggestion_lines(ctx.state["suggestions"], s))
    out += [""] + lint_lines(found["lint"], s)
    out += [""] + target_lines(place, ctx, found, s)
    out += [""] + bulleted(s["sum_skipped"], not_checked_lines(ctx, found, covered, unread, s))
    out += ["", cost_line(ctx.state, s)]
    if found["lint"]["source"] == "fallback":
        out += ["", s["rep_lint_hint"]]
    if place.root != place.home:
        out += ["", s["rep_forgotten"]]
    return "\n".join(out)


# Commands

def left_over(ctx):
    """The files in the work folder that no waiting task is about, and those that 1.6.0 left beside it."""
    waiting = {name + end for name, task in ctx.state["tasks"].items() if task["status"] == "out"
               for end in (".md", ".brief.md")}
    names = sorted(os.listdir(ctx.work)) if os.path.isdir(ctx.work) else []
    old = [ctx.work + end for end in (".brief.md", ".md", ".scan.json")]
    return ([os.path.join(ctx.work, name) for name in names if name not in waiting | {"scan.json"}]
            + [path for path in old if os.path.exists(path)])


def move_aside(ctx, paths):
    """Moves the files to a new folder beside the work folder; its path."""
    stem = folder = "%s.old-%s" % (ctx.work, datetime.now().strftime("%Y%m%d-%H%M%S"))
    number = 1
    while os.path.exists(folder):
        number += 1
        folder = "%s-%d" % (stem, number)
    os.makedirs(folder)
    for path in paths:
        os.rename(path, os.path.join(folder, os.path.basename(path)))
    return folder


def link_changed_evidence(ctx):
    """Has the units asked again whose open items have evidence in another file that changed. A unit that is read in
    this check answers for its items anyway, and a file is asked about once."""
    state, changed = ctx.state, {}
    for item in ctx.section.open:
        unit = state["files"].get(item["path"], {}).get("unit")
        if item["source"] == "review" and unit:
            changed.setdefault(unit, set()).update(
                path for path, before in state["evidence_files"].get(item["id"], {}).items()
                if (file_hash(os.path.join(ctx.top, path)) or "") != before)
    for unit, files in changed.items():
        tasks = [task for task in state["tasks"].values() if task["unit"] == unit and task["kind"] in ("unit", "link")]
        files = files.difference(*(task["files"] for task in tasks))
        busy = any(task["kind"] == "unit" or task["status"] in ("pending", "out") for task in tasks)
        if files and not busy and not health_run.is_waiting(ctx, unit):
            health_run.add_link(state, unit, files=sorted(files))


def prepare(ctx):
    """Brings the state of the check up to the files of now."""
    health_run.start_check(ctx)
    ctx.stale = stale_reasons(ctx)
    if ctx.map and not ctx.stale:
        health_run.place_files(ctx, candidates(ctx.top))
    link_changed_evidence(ctx)
    health_run.store_state(ctx.folder, ctx.state)


def cmd_scan(a):
    place = find_place(a, needs_root=False)
    try:
        head = git(place.top, "rev-parse", "--verify", "--quiet", "HEAD")
    except HealthError:
        raise HealthError(STR[place.lang]["no_commits"].format(top=place.top))
    ctx = open_check(place, {"head": head}) if place.root else None  # before the linters, which can take minutes
    section = ctx.section if ctx else Section()
    found = compute(place, section, head)
    if ctx:
        left = left_over(ctx)
        if left and a.move_leftover:
            print("MOVED " + move_aside(ctx, left))
        elif left:
            print("\n".join(["LEFTOVER %d" % len(left)] + left))
        prepare(ctx)
        os.makedirs(place.work, exist_ok=True)
        write_atomic(scan_path(place), json.dumps(found, ensure_ascii=False, indent=1) + "\n")
    print(scan_summary(place, ctx, found, section))


def cmd_next(a):
    place = find_place(a)
    ctx = open_check(place, read_scan(place))
    tasks = health_run.next_tasks(ctx)
    if not tasks and ctx.map is None:
        raise HealthError(STR[place.lang]["no_map"].format(name=place.name))
    plan = health_run.plan(ctx)
    print(json.dumps({"tasks": [{key: task[key] for key in ("id", "kind", "brief", "work", "prompt")}
                                for task in tasks],
                      "done": not tasks,
                      "plan": {key: plan[key] for key in ("first", "units", "reads", "cost_low", "cost_high")}},
                     ensure_ascii=False))


def agent_cost(work, session):
    """What an agent cost in dollars, and whether that is all of it: the pane `session`'s, else that of this session's
    subagent that names `work`. None when it cannot be told, which must not stop the check."""
    try:
        if session:
            transcript = usage.session_transcript(session)
        else:
            transcript = usage.subagent_transcript(os.environ["CLAUDE_CODE_SESSION_ID"], "health-reviewer", work, ())
        run = usage.measure(transcript)
        if session and run["reported_cost_usd"] is not None:  # Claude Code's own total for an ended session is exact
            return run["reported_cost_usd"], True
        return run["cost_usd"], run["cost_usd"] is not None and not run["unpriced_replies"]
    except Exception:  # no transcript, or one in a form usage.py does not know
        return None, False


def finish_task(ctx, entry, finish):
    """Has `finish`, health_run's `take` or `give_up`, end the task in `<id>[=<session>]`. The message when it refuses,
    which starts with the work file when that is at fault, and with the id when there is no such task to end."""
    name, _, session = entry.partition("=")
    work = os.path.join(ctx.work, name + ".md")
    cost, whole = agent_cost(work, session)
    try:
        finish(ctx, name, cost)
    except ResultError as e:
        reason = health_run.STR[ctx.lang][e.what]
        if e.what in ("unknown_task", "not_out"):
            return "%s: %s" % (name, reason)
        return "%s: %s" % (work, ": ".join(filter(None, (reason, e.detail))))
    if not whole:
        ctx.state["costs_partial"] = True
        health_run.store_state(ctx.folder, ctx.state)
    return ""


def cmd_take(a):
    place = find_place(a)
    ctx = open_check(place, read_scan(place))
    if a.give_up:
        refused = [finish_task(ctx, a.give_up, health_run.give_up)]
        if not refused[0]:
            print("GAVE UP " + a.give_up.partition("=")[0])
    else:
        refused = []
        for entry in a.tasks:
            refused.append(finish_task(ctx, entry, health_run.take))
            if not refused[-1]:  # all it says is in the state now
                for end in (".md", ".brief.md"):
                    path = os.path.join(ctx.work, entry.partition("=")[0] + end)
                    if os.path.exists(path):
                        os.remove(path)
        print("TOOK %d" % refused.count(""))
    if any(refused):
        raise HealthError("\n".join(filter(None, refused)))


def cmd_save(a):
    place = find_place(a)
    s = STR[place.lang]
    found = read_scan(place)
    ctx = open_check(place, found)
    # not next_tasks: it would hand them out
    left = [name for name, task in ctx.state["tasks"].items() if task["status"] == "out"] or health_run.ready_tasks(ctx)
    if left:
        raise HealthError(s["unfinished"].format(name=place.name, tasks=", ".join(sorted(left, key=by_number))))
    if ctx.map is None:
        raise HealthError(s["no_map"].format(name=place.name))
    today = date.today().isoformat()
    found, covered = add_map_checks(ctx, found), health_run.covered(ctx)
    unread = unread_files(ctx, found, covered)
    kept, ignored, outcome = merge(ctx, found, today)
    section = merged_section(ctx, found, kept, ignored, unread, covered, cost_text(ctx.state, s), today)
    report = render(place, ctx, found, outcome, covered, unread)
    if section != ctx.section:
        store_section(place.root, place.name, section, place.lang)
    note_evidence(ctx, kept, outcome)
    ctx.state.update(suggestions=[], costs=dict.fromkeys(ctx.state["costs"], 0.0), costs_partial=False, unread=unread)
    health_run.close_check(ctx)
    shutil.rmtree(place.work)
    print(report)


def cmd_ignore(a):
    place = find_place(a)
    s = STR[place.lang]
    if not a.reason.strip():
        raise HealthError(s["need_reason"])
    section = load_section(place.root, place.name)
    item = next((i for i in section.open if i["id"] == a.id), None)
    if item is None:
        raise HealthError(s["unknown_id"].format(id=a.id, name=place.name))
    section.open.remove(item)
    section.ignored.append(dict({k: item[k] for k in ("id", "path", "function", "kind", "source")}, reason=a.reason))
    store_section(place.root, place.name, section, place.lang)
    print(s["moved"].format(id=a.id, name=place.name))


def stop(*_):
    """End on SIGTERM as an exception does, so that run_command kills the linter and temporary files are removed."""
    sys.exit(128 + signal.SIGTERM)


def main(argv=None):
    signal.signal(signal.SIGTERM, stop)
    p = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    sub = p.add_subparsers(dest="cmd", required=True)
    commands = {}
    for name, run in (("scan", cmd_scan), ("next", cmd_next), ("take", cmd_take), ("save", cmd_save),
                      ("ignore", cmd_ignore)):
        commands[name] = q = sub.add_parser(name)
        q.set_defaults(run=run)
        q.add_argument("repo")
        q.add_argument("--dir")
        q.add_argument("--lang", choices=sorted(STR), default="en")
    commands["scan"].add_argument("--move-leftover", action="store_true")
    commands["take"].add_argument("tasks", nargs="*", metavar="id[=session]")
    commands["take"].add_argument("--give-up", metavar="id[=session]")
    commands["ignore"].add_argument("id")
    commands["ignore"].add_argument("--reason", required=True)
    a = p.parse_args(argv)
    if a.cmd == "take" and bool(a.tasks) == bool(a.give_up):
        commands["take"].error("give either task ids or --give-up <id>")
    try:
        a.run(a)
    except (HealthError, OSError) as e:
        print(e, file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()
