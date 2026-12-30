"""The project map of check-health, `map.md`: which files belong to which area, which ones set the project up and which
ones are not looked at. A person may edit it, so a line that cannot be read stops the check instead of being lost.
Standard library only.
"""
import functools
import os
import re
import stat
from dataclasses import dataclass, field

from health_base import HealthError, file_hash, git, listed_files, pipe_rows

MAX_AREAS = 40
ROLES = ("entry", "core", "adapter", "support", "test")
SKIPPED_DIRS = {"node_modules", ".the-factory"}
SKIPPED_SUFFIXES = (".svg", ".png", ".jpg", ".jpeg", ".gif", ".webp", ".ico", ".pdf", ".ttf", ".woff", ".woff2",
                    ".lock", ".min.js", ".min.css")
SKIPPED_NAMES = {"package-lock.json", "npm-shrinkwrap.json", "pnpm-lock.yaml", "go.sum", "gradle.lockfile"}

# The tables of the map in the order of their sections, with the keys of their columns.
TABLES = {
    "entries": ("where", "what"),
    "areas": ("name", "paths", "role", "needs", "note"),
    "settings": ("paths", "what"),
    "excluded": ("paths", "why"),
}
LISTS = ("paths", "needs")  # cells that hold several values, with commas between them
REQUIRED = ("where", "name", "paths")

STR = {
    "en": {
        "base": "Base: commit {commit}, {date}",
        "purpose": "Purpose", "entries": "Entry points", "areas": "Areas", "settings": "Project settings",
        "excluded": "Not looked at", "fixes": "To fix",
        "titles": {"entries": ["Where", "What"], "areas": ["Area", "Paths", "Role", "Needs", "Note"],
                   "settings": ["Paths", "What it decides"], "excluded": ["Paths", "Why"]},
        "bad_line": "this line cannot be read as part of the map",
        "bad_role": "unknown role `{role}`; use one of {roles}",
        "unmatched": "{path}: no row of the map matches this file",
        "empty_area": "area {row}: no file belongs to it (a file goes to the first row that matches)",
        "empty_settings": "project settings {row}: no file belongs to it (a file goes to the first row that matches)",
        "area_role": "area {name}: unknown role `{role}`; use one of {roles}",
        "area_needs": "area {name}: it needs `{need}`, which is not an area",
        "area_twice": "area {name}: the name is used more than once",
        "too_many": "{count} areas; at most {most} are allowed",
        "setting_changed": "{path}: this project settings file changed since the map was made",
    },
    "ko": {
        "base": "기준: 커밋 {commit}, {date}",
        "purpose": "하는 일", "entries": "진입점", "areas": "영역", "settings": "프로젝트 설정",
        "excluded": "보지 않는 것", "fixes": "고칠 것",
        "titles": {"entries": ["위치", "무엇"], "areas": ["영역", "경로", "역할", "기대는 영역", "메모"],
                   "settings": ["경로", "무엇을 정하나"], "excluded": ["경로", "이유"]},
        "bad_line": "지도에서 읽을 수 없는 줄입니다",
        "bad_role": "`{role}`은(는) 없는 역할입니다. {roles} 중 하나를 쓰세요",
        "unmatched": "{path}: 지도의 어느 줄에도 맞지 않는 파일입니다",
        "empty_area": "영역 {row}: 속한 파일이 없습니다(파일은 먼저 맞는 줄에 속합니다)",
        "empty_settings": "프로젝트 설정 {row}: 속한 파일이 없습니다(파일은 먼저 맞는 줄에 속합니다)",
        "area_role": "영역 {name}: `{role}`은(는) 없는 역할입니다. {roles} 중 하나를 쓰세요",
        "area_needs": "영역 {name}: 기대는 영역 `{need}`이(가) 지도에 없습니다",
        "area_twice": "영역 {name}: 같은 이름의 영역이 또 있습니다",
        "too_many": "영역이 {count}개입니다. {most}개까지 쓸 수 있습니다",
        "setting_changed": "{path}: 지도를 만든 뒤 바뀐 프로젝트 설정 파일입니다",
    },
}


@dataclass
class Map:
    commit: str = ""
    date: str = ""
    purpose: list = field(default_factory=list)  # lines
    entries: list = field(default_factory=list)  # dicts with the keys in TABLES, as are the next three
    areas: list = field(default_factory=list)
    settings: list = field(default_factory=list)
    excluded: list = field(default_factory=list)
    fixes: list = field(default_factory=list)


# The file

def parse_row(table, cells):
    """The row as a dict, or None when a cell is missing, extra or empty where it must not be."""
    keys = TABLES[table]
    if len(cells) != len(keys):
        return None
    row = {key: [part.strip() for part in cell.split(",") if part.strip()] if key in LISTS else cell
           for key, cell in zip(keys, cells)}
    return row if all(row[key] for key in REQUIRED if key in row) else None


def parse_base(line):
    """The commit and the date in the line under the title, or None."""
    for s in STR.values():
        found = re.fullmatch(s["base"].format(commit=r"([^\s,]+)", date=r"(\S+)"), line)
        if found:
            return ["" if value == "-" else value for value in found.groups()]
    return None


def parse_map(text, lang=None):
    """The Map in `text`, its titles in either language. Raises HealthError("map.md:<line>: ...") rather than lose a
    line, in `lang` or else in the language of the titles."""
    lines = [line.rstrip() for line in text.split("\n")]
    headings = {"## " + s[part]: part for s in STR.values() for part in ("purpose", *TABLES, "fixes")}
    s = STR[lang or ("ko" if any("## " + STR["ko"][part] in lines for part in ("purpose", *TABLES, "fixes"))
                     else "en")]

    def refuse(number, reason=s["bad_line"]):
        raise HealthError("map.md:%d: %s" % (number, reason))

    m = Map()
    titled, base, part, header = False, None, None, False
    for number, line in enumerate(lines, 1):
        if not line:
            if part == "purpose":
                m.purpose.append("")
        elif not titled:
            titled = line.startswith("# ") or refuse(number)
        elif base is None:
            base = parse_base(line) or refuse(number)
            m.commit, m.date = base
        elif line in headings:
            part, header = headings[line], False
        elif part == "purpose":
            if line.lstrip().startswith(("#", "|")):  # a mistyped heading, or the table of a heading that is gone
                refuse(number)
            m.purpose.append(line)
        elif part == "fixes":
            if not line.startswith("- "):
                refuse(number)
            m.fixes.append(line[2:].strip())
        elif part is None or not line.lstrip().startswith("|"):
            refuse(number)
        else:
            for cells in pipe_rows(line):  # none for the rule under the column titles
                if not header:
                    header = any(cells == t["titles"][part] for t in STR.values()) or refuse(number)
                    continue
                row = parse_row(part, cells) or refuse(number)
                if row.get("role", ROLES[0]) not in ROLES:
                    refuse(number, s["bad_role"].format(role=row["role"], roles=", ".join(ROLES)))
                getattr(m, part).append(row)
    if base is None:
        refuse(len(lines))
    while m.purpose and not m.purpose[-1]:
        m.purpose.pop()
    while m.purpose and not m.purpose[0]:
        m.purpose.pop(0)
    return m


def one_line(text):
    return " ".join(text.split())


def table_line(cells):
    return "|%s|" % "|".join(" %s " % cell if cell else " " for cell in cells)


def render_map(name, m, lang):
    """The text of map.md, titles in `lang`."""
    s = STR[lang]
    parts = ["# %s\n%s" % (name, s["base"].format(commit=m.commit or "-", date=m.date or "-")),
             "\n".join(["## " + s["purpose"]] + m.purpose)]
    for table, keys in TABLES.items():
        rows = [[one_line(", ".join(row[key]) if key in LISTS else row[key]).replace("|", "\\|") for key in keys]
                for row in getattr(m, table)]
        parts.append("\n".join(["## " + s[table]] +
                               [table_line(cells) for cells in [s["titles"][table], ["---"] * len(keys)] + rows]))
    parts.append("\n".join(["## " + s["fixes"]] + ["- " + one_line(fix) for fix in m.fixes]))
    return "\n\n".join(parts) + "\n"


# The files

def is_text(top, path):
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


def is_nameable(path):
    """Whether a brief can name the file: a line of it holds one path, and spaces at its ends would be lost."""
    return path == path.strip() and len(path.splitlines()) == 1


def unnameable(top):
    """The files that no brief can name, so that nobody reviews them."""
    return [path for path in listed_files(top) if not is_nameable(path) and is_text(top, path)]


def candidates(top):
    """The files the map must place: all but images, fonts, lock files, binaries, links, generated files and those that
    are `unnameable`."""
    paths = [path for path in listed_files(top) if is_nameable(path) and is_text(top, path)]
    marks = git(top, "check-attr", "-z", "--stdin", "linguist-generated",
                stdin="".join(path + "\0" for path in paths)).split("\0")
    generated = {path for path, value in zip(marks[::3], marks[2::3]) if value in ("set", "true")}
    return [path for path in paths if path not in generated]


def folder_summary(top, paths, depth=2):
    """The files under each folder, deeper folders counted in the one `depth` levels down. Bytes are by extension, ""
    for a name without one."""
    folders = {}
    for path in paths:
        *parents, name = path.split("/")
        folder = "/".join(parents[:depth]) or "."
        extension = os.path.splitext(name)[1].lower()
        try:
            size = os.path.getsize(os.path.join(top, path))
        except OSError:  # gone since it was listed
            continue
        row = folders.setdefault(folder, {"folder": folder, "files": 0, "bytes": {}})
        row["files"] += 1
        row["bytes"][extension] = row["bytes"].get(extension, 0) + size
    return [folders[folder] for folder in sorted(folders)]


# Which row a file belongs to

@functools.lru_cache(maxsize=None)
def path_regex(pattern):
    """Only `*` and `**` are special: folders named `[id]` are common."""
    if pattern.endswith("/"):
        pattern += "**"
    wild = {"**/": "(?:.*/)?", "**": ".*", "*": "[^/]*"}
    regex = "".join(wild.get(part) or re.escape(part) for part in re.split(r"(\*\*/|\*\*|\*)", pattern))
    return re.compile(regex if "*" in pattern else regex + "(?:/.*)?", re.DOTALL)


def matches(pattern, path):
    """`*` stays inside a folder, `**` does not. A name without either is that file, or all of that folder."""
    return path_regex(pattern).fullmatch(path) is not None


def owners(m, paths):
    """path -> (table, index of its row): the first row that matches, areas before settings before excluded."""
    rows = [(table, index, row["paths"]) for table in ("areas", "settings", "excluded")
            for index, row in enumerate(getattr(m, table))]
    found = {}
    for path in paths:
        for table, index, patterns in rows:
            if any(matches(pattern, path) for pattern in patterns):
                found[path] = table, index
                break
    return found


def assign(m, paths):
    """path -> ("area", its name), ("settings", "") or ("excluded", ""). A path that no row matches is left out."""
    return {path: ("area", m.areas[index]["name"]) if table == "areas" else (table, "")
            for path, (table, index) in owners(m, paths).items()}


def misplaced(m, paths, s):
    """The files without a row, then the area and settings rows without a file."""
    owned = owners(m, paths)
    used = set(owned.values())
    out = [s["unmatched"].format(path=path) for path in paths if path not in owned]
    for table, reason in (("areas", "empty_area"), ("settings", "empty_settings")):
        for index, row in enumerate(getattr(m, table)):
            if (table, index) not in used:
                out.append(s[reason].format(row=row.get("name") or ", ".join(row["paths"])))
    return out


def problems(m, paths, lang="en"):
    """Why the map cannot be used for these files; empty when it can."""
    s = STR[lang]
    out = misplaced(m, paths, s)
    names = [row["name"] for row in m.areas]
    for row in m.areas:
        if row["role"] not in ROLES:
            out.append(s["area_role"].format(name=row["name"], role=row["role"], roles=", ".join(ROLES)))
        out += [s["area_needs"].format(name=row["name"], need=need) for need in row["needs"] if need not in names]
    out += [s["area_twice"].format(name=name) for name in dict.fromkeys(names) if names.count(name) > 1]
    if len(names) > MAX_AREAS:
        out.append(s["too_many"].format(count=len(names), most=MAX_AREAS))
    return out


def setting_hashes(m, paths, top):
    """The content hash of every project settings file."""
    return {path: file_hash(os.path.join(top, path)) or ""
            for path, (table, _) in owners(m, paths).items() if table == "settings"}


def changed_settings(m, paths, top, recorded):
    """The settings files whose content is not the recorded one: changed, new or gone."""
    now = setting_hashes(m, paths, top)
    return [path for path in dict.fromkeys([*now, *recorded]) if now.get(path) != recorded.get(path)]


def stale(m, paths, top, setting_hashes, lang="en"):
    """Why the map must be updated; empty when it need not be. `setting_hashes` are those of when it was made."""
    s = STR[lang]
    return misplaced(m, paths, s) + [s["setting_changed"].format(path=path)
                                     for path in changed_settings(m, paths, top, setting_hashes)]


# Updating

def row_names(table, row):
    """What a row goes by, the name that tells it from the other rows first."""
    if table == "entries":
        return [row["where"]]
    names = [", ".join(row["paths"])] + row["paths"]
    return [row["name"]] + names if table == "areas" else names


def merge_rows(table, old, new, touched):
    """`old` with its touched rows replaced by, or dropped for, those in `new`. An added row goes behind the row it
    follows in `new`, since the first row that matches a file wins."""
    def key(row):
        return row_names(table, row)[0]

    chosen = {key(row) for row in old + new if touched.intersection(row_names(table, row))}
    fresh = {key(row): row for row in new if key(row) in chosen}
    out = []
    for row in old:
        if key(row) not in chosen:
            out.append(row)
        elif key(row) in fresh:
            out.append(fresh.pop(key(row)))
    place = 0
    for row in new:
        if key(row) in fresh:
            out.insert(place, fresh.pop(key(row)))
            place += 1
        else:
            place = next((i + 1 for i, kept in enumerate(out) if key(kept) == key(row)), place)
    return out


def merge_update(old, new, touched):
    """`old` with only the table rows named in `touched` (an area's name, a path cell or one path of it, an entry
    point's place) taken from `new`, so that what a person wrote elsewhere stays."""
    tables = {table: merge_rows(table, getattr(old, table), getattr(new, table), touched) for table in TABLES}
    return Map(new.commit, new.date, list(old.purpose), fixes=[], **tables)
