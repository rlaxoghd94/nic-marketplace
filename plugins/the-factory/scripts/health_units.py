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


def new_name(base, taken):
    """`base`, or `base` with the first free number from 2 behind it."""
    name, number = base, 2
    while name in taken:
        name, number = "%s-%d" % (base, number), number + 1
    taken.add(name)
    return name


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


def join(files, kept, sizes):
    """Puts the new `files` of an area into its units. `kept` is path -> unit for the area's other files."""
    full = {unit for path, unit in kept.items() if sizes[path] > UNIT_BYTES}
    open_units = set(kept.values()) - full or full
    folders = {}
    for path, unit in kept.items():
        if unit in open_units:
            folders.setdefault(os.path.dirname(path), Counter())[unit] += 1
    last = max(open_units, key=by_number)
    out = {}
    for path in files:
        counts = folders.get(os.path.dirname(path), {last: 1})
        out[path] = min(counts, key=lambda unit: (-counts[unit], by_number(unit)))
    return out


def split(m, sizes, previous):
    """path -> unit. `sizes` is path -> bytes, `previous` the result of the last check: its files stay where they are
    unless their unit has outgrown the limit."""
    index = {row["name"]: i for i, row in reversed(list(enumerate(m.areas)))}
    mapping, area_of = {}, {}
    for path, (table, name) in assign(m, sorted(sizes)).items():
        if table == "settings":
            mapping[path] = SETTINGS_UNIT
        elif table == "area" and m.areas[index[name]]["role"] != "test":
            area_of[path] = index[name]
    # A name of the last check is not given to other files: its answers would seem to be about them.
    taken = {SETTINGS_UNIT, *previous.values()}

    units, untouched = {}, {}
    for area, files in by_area(area_of, area_of).items():
        kept = {path: previous[path] for path in files if previous.get(path, SETTINGS_UNIT) != SETTINGS_UNIT}
        if not kept:
            untouched[area] = files
            continue
        for path, unit in (kept | join([path for path in files if path not in kept], kept, sizes)).items():
            units.setdefault(unit, []).append(path)
    for unit in sorted(units, key=by_number):
        files = units[unit]
        pieces = [files]
        if total(files, sizes) > UNIT_BYTES * 2 or (len(files) > 1 and max(sizes[p] for p in files) > UNIT_BYTES):
            pieces = [piece for _, cuts in cut_areas(m, by_area(files, area_of), sizes) for piece in cuts]
        for i, piece in enumerate(pieces):
            mapping.update(dict.fromkeys(piece, new_name(unit, taken) if i else unit))
    for name, pieces in cut_areas(m, untouched, sizes):
        base = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-") or "area"
        for piece in pieces:
            mapping.update(dict.fromkeys(piece, new_name(base, taken)))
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
    """The units of the last check that were split again. `split` names the new parts after the unit they come from,
    which is what shows it: the unit's old files may all still be in it."""
    old, now = set(previous.values()) - {SETTINGS_UNIT}, set(mapping.values())
    return {name.rpartition("-")[0] for name in now - old} & old & now
