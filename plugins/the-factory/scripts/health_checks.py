"""The checks check-health computes without an agent: lint violations by rule, areas that import each other in a ring,
and long Python functions. The same code always gives the same items; an item is a ledger item without `id`, `since`
and `checks`. Standard library only.
"""
import ast
import collections
import functools
import os
import sys
import warnings

from health_base import read_lines, say
from health_units import components, readable

LONG_LINES = 80
MAX_BRANCHES = 15
MAX_LINT_RULES = 10
HOT_COMMITS = 3
CHURN_DAYS = 30
LINT_PLACES = 3
CYCLE_PLACES = 6
MAX_CODE = 200  # characters of an evidence line; a minified file is one line
MAX_PATHS = 10  # named in one line for the report

# The languages by file extension.
LANGUAGES = {
    ".py": "Python", ".kt": "Kotlin", ".kts": "Kotlin", ".java": "Java",
    ".js": "JavaScript", ".jsx": "JavaScript", ".mjs": "JavaScript", ".cjs": "JavaScript",
    ".ts": "TypeScript", ".tsx": "TypeScript", ".mts": "TypeScript", ".cts": "TypeScript",
    ".vue": "Vue", ".svelte": "Svelte", ".go": "Go", ".rs": "Rust", ".rb": "Ruby", ".php": "PHP", ".swift": "Swift",
    ".c": "C", ".h": "C", ".cc": "C++", ".cpp": "C++", ".cxx": "C++", ".hpp": "C++", ".m": "Objective-C",
    ".cs": "C#", ".scala": "Scala", ".groovy": "Groovy", ".clj": "Clojure", ".dart": "Dart", ".ex": "Elixir",
    ".exs": "Elixir", ".erl": "Erlang", ".hs": "Haskell", ".lua": "Lua", ".pl": "Perl", ".r": "R", ".jl": "Julia",
    ".zig": "Zig", ".sh": "Shell", ".bash": "Shell", ".zsh": "Shell", ".ps1": "PowerShell",
}

FUNCTIONS = (ast.FunctionDef, ast.AsyncFunctionDef)
# match_case is not there before Python 3.10
BRANCHES = tuple(getattr(ast, name) for name in ("If", "For", "AsyncFor", "While", "ExceptHandler", "match_case",
                                                 "IfExp") if hasattr(ast, name))

STR = {
    "en": {
        "lint_title": "{rule} · {n} place{n:s}",
        "lint_problem": "Places where the linter reports a violation of `{rule}`: {n}.",
        "lint_problem_unnamed": "Places where the linter reports a problem without a rule name: {n}.",
        "lint_fix": "Fix the places, or turn the rule off in the linter's settings if the project does not want it.",
        "cycle_title": "{a} and {b} import each other",
        "cycle_title_many": "{n} areas import each other in a ring",
        "cycle_note": "{src} imports {dst}",
        "cycle_problem": "These areas depend on each other, so none of them can be changed or tested without the "
                         "others: {areas}.",
        "cycle_fix": "Move what several of them need into an area that imports none of them, or remove the imports of "
                     "one direction.",
        "long_title": "`{function}()` is {lines} line{lines:s} with {branches} branch{branches:es}",
        "long_note": "lines {start}-{end}",
        "long_problem": "The function is over the limit of {max_lines} lines or {max_branches} branches, so it is hard "
                        "to read and to test in full.",
        "long_churn": " It changed in {n} commits in the last {days} days.",
        "long_fix": "Split it into smaller functions that do one thing each.",
        "imports_not_read": "Import rings: the imports of these areas cannot be read: {areas}",
        "imports_too_big": "Import rings and the order of the review: the imports of these files were not read, since "
                           "the files are very large or have very long lines: {paths}",
        "functions_not_measured": "Long functions: only Python is measured, not {languages}",
        "python_not_parsed": "Long functions: these files are not Python that {version} can read: {paths}",
    },
    "ko": {
        "lint_title": "{rule} · {n}곳",
        "lint_problem": "린터가 `{rule}` 규칙 위반을 {n}곳에서 알렸습니다.",
        "lint_problem_unnamed": "린터가 규칙 이름 없는 문제를 {n}곳에서 알렸습니다.",
        "lint_fix": "해당 위치를 고칩니다. 프로젝트에 필요 없는 규칙이면 린터 설정에서 끕니다.",
        "cycle_title": "{a} 영역과 {b} 영역이 서로 import함",
        "cycle_title_many": "영역 {n}개가 고리를 이루어 서로 import함",
        "cycle_note": "{src} 영역이 {dst} 영역을 import함",
        "cycle_problem": "다음 영역들이 서로 기대고 있어 하나만 따로 고치거나 테스트할 수 없습니다: {areas}.",
        "cycle_fix": "여러 영역이 함께 쓰는 것을 이 영역들을 import하지 않는 영역으로 옮기거나, 한쪽 방향의 import를 없앱니다.",
        "long_title": "`{function}()` 함수가 {lines}줄이고 분기가 {branches}개임",
        "long_note": "{start}-{end}줄",
        "long_problem": "함수가 기준({max_lines}줄, 분기 {max_branches}개)을 넘어 읽기 어렵고 빠짐없이 테스트하기 어렵습니다.",
        "long_churn": " 최근 {days}일 커밋 {n}개에서 바뀌었습니다.",
        "long_fix": "한 가지 일만 하는 작은 함수로 나눕니다.",
        "imports_not_read": "순환 import: 다음 영역은 import를 읽지 못합니다: {areas}",
        "imports_too_big": "순환 import와 검토 순서: 다음 파일은 너무 크거나 한 줄이 너무 길어 import를 읽지 않았습니다: "
                           "{paths}",
        "functions_not_measured": "긴 함수: Python만 잽니다. 재지 않은 언어: {languages}",
        "python_not_parsed": "긴 함수: 다음 파일은 {version}의 문법으로 읽지 못합니다: {paths}",
    },
}


def make_item(source, path, function, title, problem, fix, evidence, total, rerun=""):
    return {"severity": "P2", "title": title, "path": path, "function": function, "kind": "maintenance",
            "source": source, "problem": problem, "fix": fix, "evidence": evidence, "evidence_total": total,
            "rerun": rerun}


def in_order(items):
    return sorted(items, key=lambda item: (item["source"], item["path"], item["function"]))


def clipped(code):
    code = code.strip()
    return code if len(code) <= MAX_CODE else code[:MAX_CODE - 1] + "…"


def place(path, line, code, note):
    return {"path": path, "line": line, "code": clipped(code), "note": " ".join(note.split())}


def line_text(lines, number):
    """The text of a line counted from 1, "" when there is no such line."""
    return lines[number - 1].decode("utf-8", errors="replace") if 0 < number <= len(lines) else ""


# Lint

def lint_items(top, lint, lang="en", keep=()):
    """One item for each of the rules with the most violations, and how many rules are left over. The rules in `keep`
    get one too: an item in the ledger must not seem to be gone because other rules have more. A hit may name the
    `command` that found it."""
    s = STR[lang]
    rules = collections.defaultdict(list)
    for hit in lint["hits"]:
        # some linters print line 0 for a whole file; the ledger counts from 1
        rules[hit["rule"]].append((hit["path"], max(1, hit["line"] or 1), hit["message"],
                                   hit.get("command", "")))
    ranked = sorted(rules, key=lambda rule: (-len(rules[rule]), rule))
    shown = ranked[:MAX_LINT_RULES] + [rule for rule in ranked[MAX_LINT_RULES:] if rule in keep]
    items = []
    for rule in shown:
        n = len(rules[rule])
        commands = {command for *_, command in rules[rule]} - {""}
        # two linters can share a name, such as the "-" for no rule; then the first command stands for both
        rerun = commands.pop() if len(commands) == 1 else (lint["commands"] or [""])[0]
        evidence = [place(path, line, line_text(read_lines(top, path), line), message)
                    for path, line, message, _ in sorted(rules[rule])[:LINT_PLACES]]
        problem = s["lint_problem_unnamed" if rule == "-" else "lint_problem"].format(rule=rule, n=n)
        items.append(make_item("lint", "-", rule, say(s["lint_title"], rule=rule, n=n), problem, s["lint_fix"],
                               evidence, n, rerun))
    return in_order(items), len(ranked) - len(shown)


# Import rings

def cycle_items(m, assignment, edges, lang="en"):
    """One item for each group of areas that import each other, with one import for each direction."""
    s = STR[lang]
    first, needs = {}, {row["name"]: set() for row in m.areas}  # first: (area, area) -> the import to show
    for e in sorted(edges, key=lambda e: (e["src"], e["line"], e["dst"], e["code"])):
        (kind, src), (other, dst) = (assignment.get(e[end], ("", "")) for end in ("src", "dst"))
        if kind == other == "area" and src != dst:
            first.setdefault((src, dst), e)
            needs[src].add(dst)
    items = []
    for ring in (sorted(names) for names in components(needs) if len(names) > 1):
        ways = sorted(way for way in first if way[0] in ring and way[1] in ring)
        evidence = [place(first[way]["src"], first[way]["line"], first[way]["code"],
                          s["cycle_note"].format(src=way[0], dst=way[1])) for way in ways[:CYCLE_PLACES]]
        title = (s["cycle_title"].format(a=ring[0], b=ring[1]) if len(ring) == 2 else
                 s["cycle_title_many"].format(n=len(ring)))
        items.append(make_item("cycle", "-", " <-> ".join(ring), title,
                               s["cycle_problem"].format(areas=", ".join(ring)), s["cycle_fix"], evidence, len(ways)))
    return in_order(items)


# Long functions

def branches(node):
    """The branches below `node`, those of the functions inside it too. `a and b and c` are two."""
    count = 0
    for child in ast.walk(node):
        if isinstance(child, BRANCHES):
            count += 1
        elif isinstance(child, ast.BoolOp):
            count += len(child.values) - 1
        elif isinstance(child, ast.comprehension):
            count += len(child.ifs)
    return count


def parse(lines):
    """The syntax tree, or None when Python cannot read the file."""
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        try:
            return ast.parse(b"".join(lines))
        except (SyntaxError, ValueError, RecursionError, MemoryError):
            return None


def functions(tree):
    """(qualified name, node) of every function and method, the ones inside other functions too."""
    left = [("", tree)]
    while left:
        scope, node = left.pop()
        for child in ast.iter_child_nodes(node):
            if isinstance(child, FUNCTIONS + (ast.ClassDef,)):
                name = scope + child.name
                if isinstance(child, FUNCTIONS):
                    yield name, child
                left.append((name + ".", child))
            elif not isinstance(child, ast.expr):
                left.append((scope, child))


@functools.lru_cache(maxsize=128)
def function_names(source):
    """The qualified names of the functions in the text of a Python file; none when it cannot be parsed."""
    tree = parse([source])
    return frozenset(name for name, _ in functions(tree)) if tree else frozenset()


def qualified(top, path, function):
    """The one name for a function of a Python file, `Store.load` for `load`, when only one function there can be meant.
    Any other name is returned as it is."""
    if not path.endswith(".py"):
        return function
    names = function_names(b"".join(read_lines(top, path)))
    meant = [name for name in names if name.endswith("." + function)]
    return meant[0] if function not in names and len(meant) == 1 else function


def long_functions(tree):
    """name -> (lines, branches, node) of the functions over a limit. Of several with one name, such as a property and
    its setter, the longest: the ledger tells items apart by file and name."""
    found = {}
    for name, node in functions(tree):
        size = node.end_lineno - node.lineno + 1, branches(node)
        if size[0] <= LONG_LINES and size[1] <= MAX_BRANCHES:
            continue
        if name not in found or (size, -node.lineno) > (found[name][:2], -found[name][2].lineno):
            found[name] = size + (node,)
    return found


def long_function_items(top, paths, churn, lang="en"):
    """One item for each Python function over a limit, and the Python files that cannot be parsed. `churn` is
    path -> commits in the last CHURN_DAYS days."""
    s = STR[lang]
    items, unparsed = [], []
    for path in sorted(paths):
        if not path.endswith(".py"):
            continue
        lines = read_lines(top, path)
        tree = parse(lines)
        if tree is None:
            unparsed.append(path)
            continue
        problem = s["long_problem"].format(max_lines=LONG_LINES, max_branches=MAX_BRANCHES)
        if churn.get(path, 0) >= HOT_COMMITS:
            problem += s["long_churn"].format(n=churn[path], days=CHURN_DAYS)
        for name, (length, count, node) in long_functions(tree).items():
            note = s["long_note"].format(start=node.lineno, end=node.end_lineno)
            title = say(s["long_title"], function=name, lines=length, branches=count)
            items.append(make_item("complexity", path, name, title, problem, s["long_fix"],
                                   [place(path, node.lineno, line_text(lines, node.lineno), note)], 1))
    return in_order(items), unparsed


# What these checks leave out

def paths_text(paths):
    more = len(paths) - MAX_PATHS
    return ", ".join(paths[:MAX_PATHS]) + (" (+%d)" % more if more > 0 else "")


def not_checked(m, assignment, paths, lang="en", unparsed=(), too_big=()):
    """The lines for the report: the areas in none of whose files imports can be read, the files `too_big` to read their
    imports, the languages whose functions are not measured, and the Python files that could not be parsed."""
    s = STR[lang]
    used, read = collections.defaultdict(set), set()  # used: area -> its languages; read: areas with imports to read
    for path in paths:
        kind, area = assignment.get(path, ("", ""))
        language = LANGUAGES.get(os.path.splitext(path)[1].lower())
        if kind == "area" and language:
            used[area].add(language)
            if readable(path):
                read.add(area)
    unread = ["%s (%s)" % (row["name"], ", ".join(sorted(used[row["name"]]))) for row in m.areas
              if used[row["name"]] and row["name"] not in read]
    unmeasured = sorted(set().union(*used.values()) - {"Python"})
    out = []
    if unread:
        out.append(s["imports_not_read"].format(areas=", ".join(unread)))
    if too_big:
        out.append(s["imports_too_big"].format(paths=paths_text(too_big)))
    if unmeasured:
        out.append(s["functions_not_measured"].format(languages=", ".join(unmeasured)))
    if unparsed:
        out.append(s["python_not_parsed"].format(version="Python %d.%d" % sys.version_info[:2],
                                                 paths=paths_text(unparsed)))
    return out
