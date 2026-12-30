"""Splits the files of a project map into review units: what one agent reads at a time. The split is kept between
checks, so that only what changed is reviewed again. It also reads the imports, which give the order of the review.
Standard library only.
"""
import ast
import os
import posixpath
import re
import warnings
from bisect import bisect_right
from collections import Counter

from health_base import read_lines
from health_map import ROLES, assign

UNIT_BYTES = 150 * 1024
SETTINGS_UNIT = "settings"
# The imports of a file over either limit are not read: it is generated or minified, and reading it can take minutes.
IMPORT_FILE_BYTES = 512 * 1024
IMPORT_LINE_BYTES = 5000
JVM_SUFFIXES = (".kt", ".kts", ".java")
JS_SUFFIXES = (".ts", ".tsx", ".mts", ".cts", ".js", ".jsx", ".mjs", ".cjs")  # the order they are tried in

# Strings are matched too, so that a // inside one does not start a comment.
COMMENT = re.compile(r'''"""[\s\S]*?"""|"(?:\\.|[^"\\\n])*"|'(?:\\.|[^'\\\n])*'|`(?:\\[\s\S]|[^`\\])*`'''
                     r"|(?P<comment>//[^\n]*|/\*[\s\S]*?(?:\*/|\Z))")
JVM_PACKAGE = re.compile(r"^[ \t]*package[ \t]+([\w.`]+)", re.M)
JVM_IMPORT = re.compile(r"^[ \t]*import[ \t]+(?:static[ \t]+)?([\w.`]+\*?)", re.M)
# At the start of a line, so what is declared inside a class is left out: annotations, modifiers, the keyword, type
# parameters, the type that an extension is for, the name.
JVM_DECLARATION = re.compile(r"^(?:@[\w.:]+(?:\([^)\n]*\))?[ \t]+)*(?:[a-z-]+[ \t]+)*"
                             r"(?:class|@?interface|object|enum|record|fun|va[lr]|typealias)[ \t]+"
                             r"(?:<[^(=\n]*>[ \t]*)?(?:[\w`]+(?:<[^(=:\n]*>)?\??\.)*(`[^`\n]+`|\w+)", re.M)
JS_IMPORT = re.compile(r'''(?:^|;)[ \t]*(?:import|export)\b(?:[\w$\s{},*]*?\bfrom)?'''
                       r'''\s*(['"])(?P<a>\.\.?(?:/[^'"\n]*)?)\1'''
                       r'''|(?<![\w.$])(?:require|import)\s*\(\s*(['"])(?P<b>\.\.?(?:/[^'"\n]*)?)\3''', re.M)


def total(files, sizes):
    return sum(sizes[path] for path in files)


def by_number(name):
    """Sorts core-2 before core-10."""
    return [int(part) if i % 2 else part for i, part in enumerate(re.split(r"([0-9]+)", name))]


def split_from(name):
    """The unit that `name` would be a part of, as `split` names the parts of a unit it splits again; "" for none."""
    base, _, number = name.rpartition("-")
    return base if re.fullmatch("[0-9]+", number) else ""


def part_name(unit, taken):
    """A name for a further part of `unit`."""
    number = 2
    while "%s-%d" % (unit, number) in taken:
        number += 1
    return "%s-%d" % (unit, number)


def new_name(area, taken, old):
    """A name for a unit of new files. It never reads as a part of one of the `old` units: see `regrouped`."""
    base = re.sub(r"[^a-z0-9]+", "-", area.lower()).strip("-") or "area"
    if base not in taken and split_from(base) not in old:
        return base
    if base not in old and split_from(base) not in old:
        return part_name(base, taken)
    number = 1
    while "%s-new%d" % (base, number) in taken:
        number += 1
    return "%s-new%d" % (base, number)


def subfolders(files):
    """The files by folder, one level below the deepest folder that holds them all."""
    parents = [path.split("/")[:-1] for path in files]
    depth = len(os.path.commonprefix(parents))
    groups = {}
    for path, parent in zip(files, parents):
        groups.setdefault(parent[depth] if len(parent) > depth else "", []).append(path)
    return [groups[folder] for folder in sorted(groups)]


def cut(files, sizes, levels=2):
    """`files` in lists that fit in a unit: by folder, `levels` deep, then in name order. What is next to each other
    shares a list while it fits. A file over the limit is alone."""
    if total(files, sizes) <= UNIT_BYTES:
        return [files]
    if levels:
        pieces = [piece for group in subfolders(files) for piece in cut(group, sizes, levels - 1)]
    else:
        pieces = [[path] for path in sorted(files)]
    out = [[]]
    for piece in pieces:
        if out[-1] and total(out[-1] + piece, sizes) > UNIT_BYTES:
            out.append([])
        out[-1] = out[-1] + piece
    return out


def cut_areas(m, areas, sizes):
    """(name of the area, lists of files) for the files of each area; `areas` is row index -> files. A small area joins
    the row next to it. The files over the limit come last: they must not part the small ones around them."""
    groups = []  # [indexes of the rows, files]
    for index in sorted(areas):
        files = areas[index]
        if groups:
            rows, before = groups[-1]
            if (rows[-1] == index - 1 and m.areas[rows[-1]]["role"] == m.areas[index]["role"]
                    and min(total(before, sizes), total(files, sizes)) < UNIT_BYTES / 4
                    and total(before + files, sizes) <= UNIT_BYTES):
                groups[-1] = [rows + [index], before + files]
                continue
        groups.append([[index], files])
    out = []
    for rows, files in groups:
        small = [path for path in files if sizes[path] <= UNIT_BYTES]
        pieces = (cut(small, sizes) if small else []) + [[path] for path in files if sizes[path] > UNIT_BYTES]
        out.append((m.areas[rows[0]]["name"], pieces))
    return out


def by_area(files, area_of):
    out = {}
    for path in sorted(files):
        out.setdefault(area_of[path], []).append(path)
    return out


def units_of_areas(m, kept, area_of):
    """Row index of an area -> the units its new files may join, `kept` being path -> unit. A unit belongs to the area
    of most of its files: a file that a changed map moved to another area stays, but must not draw others after it. An
    area without a unit of its own uses those it shares with an area of the same role, as merged areas do."""
    counts = {}
    for path, unit in kept.items():
        counts.setdefault(unit, Counter())[area_of[path]] += 1
    own, shared = {}, {}
    for unit, count in counts.items():
        owner = min(count, key=lambda area: (-count[area], area))
        own.setdefault(owner, set()).add(unit)
        for area in count:
            if m.areas[area]["role"] == m.areas[owner]["role"]:
                shared.setdefault(area, set()).add(unit)
    return shared | own


def join(files, units, kept):
    """path -> unit for the new `files` of an area: the one of `units` with most files of the same folder, else the
    last one."""
    folders = {}
    for path, unit in kept.items():
        if unit in units:
            folders.setdefault(os.path.dirname(path), Counter())[unit] += 1
    last = max(units, key=by_number)
    out = {}
    for path in files:
        counts = folders.get(os.path.dirname(path), {last: 1})
        out[path] = min(counts, key=lambda unit: (-counts[unit], by_number(unit)))
    return out


def files_by(key_of):
    """key -> its files in name order, for path -> key."""
    out = {}
    for path in sorted(key_of):
        out.setdefault(key_of[path], []).append(path)
    return out


def split(m, sizes, previous):
    """path -> unit. `sizes` is path -> bytes, `previous` the result of the last check: its files stay where they are
    unless their unit outgrew twice the limit, or the file itself outgrew the limit."""
    index = {row["name"]: i for i, row in reversed(list(enumerate(m.areas)))}
    mapping, area_of = {}, {}
    for path, (table, name) in assign(m, sorted(sizes)).items():
        if table == "settings":
            mapping[path] = SETTINGS_UNIT
        elif table == "area" and m.areas[index[name]]["role"] != "test":
            area_of[path] = index[name]
    old = set(previous.values()) - {SETTINGS_UNIT}
    # A name of the last check is not given to other files: its answers would seem to be about them.
    taken = old | {SETTINGS_UNIT}
    big = {path for path in area_of if sizes[path] > UNIT_BYTES}

    kept = {path: previous[path] for path in area_of if previous.get(path) in old}
    for files in files_by(kept).values():
        grown = [path for path in files if path in big]
        for path in grown[len(grown) == len(files):]:  # one file keeps the unit when none else would
            del kept[path]
    alone = {kept[path] for path in big & kept.keys()}
    joinable = units_of_areas(m, {path: unit for path, unit in kept.items() if unit not in alone}, area_of)
    fresh = {}  # row index -> files that get a new unit
    joined = dict(kept)
    for area, files in files_by({path: area for path, area in area_of.items() if path not in kept}).items():
        joining = [path for path in files if path not in big] if area in joinable else []
        if joining:
            joined.update(join(joining, joinable[area], kept))
        if len(joining) < len(files):
            fresh[area] = [path for path in files if path not in joined]

    units = files_by(joined)
    for unit in sorted(units, key=by_number):
        pieces = [units[unit]]
        if total(units[unit], sizes) > UNIT_BYTES * 2:
            areas = files_by({path: area_of[path] for path in units[unit]})
            pieces = [piece for _, cuts in cut_areas(m, areas, sizes) for piece in cuts]
        for i, piece in enumerate(pieces):
            name = part_name(unit, taken) if i else unit
            taken.add(name)
            mapping.update(dict.fromkeys(piece, name))
    for area, pieces in cut_areas(m, fresh, sizes):
        for piece in pieces:
            name = new_name(area, taken, old)
            taken.add(name)
            mapping.update(dict.fromkeys(piece, name))
    return dict(sorted(mapping.items()))


def unit_roles(m, mapping):
    """unit -> role. A changed map can leave files of several roles in a unit: the role of most of them counts, then
    the first one in ROLES."""
    roles = {row["name"]: row["role"] for row in reversed(m.areas)}
    counts = {}
    for path, (table, name) in assign(m, sorted(mapping)).items():
        if table == "area" and mapping[path] != SETTINGS_UNIT:
            counts.setdefault(mapping[path], Counter())[roles[name]] += 1
    out = {unit: min(count, key=lambda role: (-count[role], ROLES.index(role))) for unit, count in counts.items()}
    if SETTINGS_UNIT in mapping.values():
        out[SETTINGS_UNIT] = "settings"
    return out


def regrouped(previous, mapping):
    """The units of the last check that were split again. The names of the new units show it, since the old files may
    all still be in the unit that was split."""
    old, now = set(previous.values()) - {SETTINGS_UNIT}, set(mapping.values())
    return {split_from(name) for name in now - old} & old & now


def suffix(path):
    return os.path.splitext(path)[1].lower()


def readable(path):
    """Whether the imports of such a file can be read."""
    return suffix(path) in (".py",) + JVM_SUFFIXES + JS_SUFFIXES


def read_text(top, path):
    """The text of a file with its lines ending in \\n; "" when it cannot be read, is not UTF-8 or is over the limits
    for reading imports."""
    lines = read_lines(top, path)
    if over_limits(lines):
        return ""
    try:
        text = b"".join(lines).decode("utf-8-sig")
    except UnicodeDecodeError:
        return ""
    return text.replace("\r\n", "\n").replace("\r", " ")


def without_comments(text):
    """`text` with spaces for the comments; every line keeps its number."""
    return COMMENT.sub(lambda found: re.sub(r"[^\n]", " ", found[0]) if found["comment"] else found[0], text)


def line_counter(text):
    """position in `text` -> its line, counted from 1."""
    ends = [found.start() for found in re.finditer("\n", text)]
    return lambda position: bisect_right(ends, position - 1) + 1


def without_import_reading(top, paths):
    """Those of `paths` whose imports could be read but for the limits."""
    return [path for path in paths if readable(path) and over_limits(read_lines(top, path))]


def over_limits(lines):
    return sum(map(len, lines)) > IMPORT_FILE_BYTES or max(map(len, lines), default=0) > IMPORT_LINE_BYTES


def python_imports(texts, known):
    """(src, dst, line) for the Python files in `texts`, path -> text; `known` holds every path."""
    tops = sorted({path.split("/")[0] for path in known if "/" in path})
    tops = [folder for folder in tops if folder + "/__init__.py" not in known]

    def module(roots, parts):
        for root in roots:
            base = "/".join(root + parts)
            for path in (base + "/__init__.py", base + ".py"):
                if path in known:
                    return path
        return None

    def first(searches):
        return next((path for path in searches if path), None)

    for src, text in texts.items():
        try:
            with warnings.catch_warnings():
                warnings.simplefilter("ignore")  # an invalid escape in the code under review
                tree = ast.parse(text)
        except (SyntaxError, ValueError, RecursionError, MemoryError):
            continue
        folder = src.split("/")[:-1]
        # Two folders can hold a module of the same name: the one of the file itself comes first.
        roots = [[name] for name in tops if name in folder[:1]] + [[]] + [[name] for name in tops
                                                                         if name not in folder[:1]]
        places = (roots, [folder])  # a script that is run finds the files beside it, but the roots come first
        for node in ast.walk(tree):
            found = []
            if isinstance(node, ast.Import):
                found = [first(module(where, alias.name.split(".")) for where in places) for alias in node.names]
            elif isinstance(node, ast.ImportFrom):
                up = node.level - 1
                if up > len(folder):
                    continue
                parts = node.module.split(".") if node.module else []
                froms = ([folder[:len(folder) - up]],) if node.level else places
                found = [first(module(where, names) for where in froms for names in (parts + [alias.name], parts))
                         for alias in node.names]
            for dst in found:
                yield src, dst, node.lineno


def jvm_imports(texts):
    """(src, dst, line) for the Kotlin and Java files in `texts`, path -> text."""
    texts = {path: without_comments(text) for path, text in texts.items()}
    declared = {}  # package -> name -> files; an extension function can have its name in several files
    for path, text in texts.items():
        package = JVM_PACKAGE.search(text)
        names = declared.setdefault(package[1].replace("`", "") if package else "", {})
        for found in JVM_DECLARATION.finditer(text):
            names.setdefault(found[1].strip("`"), set()).add(path)

    def files(name):
        if name.endswith(".*") and name[:-2] in declared:
            return set().union(*declared[name[:-2]].values())
        parts = name.split(".")
        for i in range(len(parts) - 1, 0, -1):  # a.b.C.inner is in the file of a.b.C
            package = declared.get(".".join(parts[:i]), {})
            if parts[i] in package:
                return package[parts[i]]
        return set()

    for src, text in texts.items():
        line_at = line_counter(text)
        for found in JVM_IMPORT.finditer(text):
            for dst in files(found[1].replace("`", "")):
                yield src, dst, line_at(found.start(1))


def js_imports(texts, known):
    """(src, dst, line) for the JavaScript and TypeScript files in `texts`, path -> text; `known` holds every path."""
    endings = JS_SUFFIXES + (".d.ts",)
    for src, text in texts.items():
        text = without_comments(text)
        line_at = line_counter(text)
        for found in JS_IMPORT.finditer(text):
            group = "a" if found["a"] else "b"
            base = posixpath.normpath(posixpath.join(posixpath.dirname(src), found[group]))
            tries = [base] + [base + end for end in endings] + [posixpath.join(base, "index" + end) for end in endings]
            stem, end = posixpath.splitext(base)
            if end in (".js", ".jsx", ".mjs", ".cjs"):  # TypeScript names the file that it compiles to
                tries += [stem + end.replace("js", "ts"), stem + ".tsx"]
            yield src, next((path for path in tries if path in known), None), line_at(found.start(group))


def file_edges(top, paths):
    """The imports between the files `paths` of the repository `top`: dicts of src, dst, line and code, the text of
    that line. An import of anything else is left out, as are those of a file that cannot be read."""
    known = set(paths)
    texts = {path: read_text(top, path) for path in sorted(known) if readable(path)}
    python, jvm, js = ({path: text for path, text in texts.items() if suffix(path) in ends}
                       for ends in ((".py",), JVM_SUFFIXES, JS_SUFFIXES))
    found = {(src, line, dst) for edges in (python_imports(python, known), jvm_imports(jvm), js_imports(js, known))
             for src, dst, line in edges if dst and dst != src}
    lines = {src: texts[src].split("\n") for src, _, _ in found}
    return [{"src": src, "dst": dst, "line": line, "code": lines[src][line - 1].strip()}
            for src, line, dst in sorted(found)]


def unit_edges(m, mapping, edges):
    """unit -> the units it depends on. The imports in `edges` give them, and the map for an area without a file whose
    imports can be read. Every unit depends on the settings, which depend on nothing: they are reviewed first."""
    needs = {unit: set() for unit in sorted(set(mapping.values()))}
    for edge in edges:
        if edge["src"] in mapping and edge["dst"] in mapping:
            needs[mapping[edge["src"]]].add(mapping[edge["dst"]])
    files = {}
    for path, (table, name) in assign(m, sorted(mapping)).items():
        if table == "area":
            files.setdefault(name, []).append(path)
    units = {name: {mapping[path] for path in paths} for name, paths in files.items()}
    for row in m.areas:
        if row["name"] in files and not any(readable(path) for path in files[row["name"]]):
            for unit in units[row["name"]]:
                needs[unit].update(*(units.get(name, ()) for name in row["needs"]))
    for unit in needs:
        needs[unit] = (needs[unit] | {SETTINGS_UNIT} & needs.keys()) - {unit}
    if SETTINGS_UNIT in needs:
        needs[SETTINGS_UNIT] = set()
    return needs


def without_settings(needs):
    """`needs` without the dependencies on the settings, which every unit has, and those of the settings."""
    return {unit: set() if unit == SETTINGS_UNIT else (others & needs.keys()) - {unit, SETTINGS_UNIT}
            for unit, others in needs.items()}


def components(needs):
    """The units in sets that depend on each other in a ring, most of them of one unit; a set comes after those it
    depends on. Tarjan's algorithm, with a list in place of recursion."""
    number, low, stack, on_stack, out = {}, {}, [], set(), []
    for start in sorted(needs):
        if start in number:
            continue
        work = [(start, None)]
        while work:
            unit, others = work.pop()
            if others is None:
                number[unit] = low[unit] = len(number)
                stack.append(unit)
                on_stack.add(unit)
                others = iter(sorted(needs[unit]))
            for other in others:
                if other not in number:
                    work += [(unit, others), (other, None)]
                    break
                if other in on_stack:
                    low[unit] = min(low[unit], low[other])
            else:
                if work:
                    parent = work[-1][0]
                    low[parent] = min(low[parent], low[unit])
                if low[unit] == number[unit]:
                    ring = set(stack[stack.index(unit):])
                    del stack[-len(ring):]
                    on_stack -= ring
                    out.append(ring)
    return out


def levels(needs):
    """unit -> its place in the order of review: 0 when it depends on nothing but the settings, else one more than the
    highest it depends on. Units in a ring share a level."""
    needs = without_settings(needs)
    out = {}
    for ring in components(needs):
        below = set().union(*(needs[unit] for unit in ring)) - ring
        out.update(dict.fromkeys(ring, max((out[unit] + 1 for unit in below), default=0)))
    return out


def rings(needs):
    """The sets of two or more units that depend on each other in a ring, by their smallest member."""
    return sorted((ring for ring in components(without_settings(needs)) if len(ring) > 1), key=min)
