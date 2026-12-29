"""Splits the files of a project map into review units: what one agent reads at a time. The split is kept between
checks, so that only what changed is reviewed again.
Standard library only.
"""
import os
import re
from collections import Counter

from health_map import ROLES, assign

UNIT_BYTES = 150 * 1024
SETTINGS_UNIT = "settings"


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
    the row next to it."""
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
    return [(m.areas[rows[0]]["name"], cut(files, sizes)) for rows, files in groups]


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
