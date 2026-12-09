"""Deterministic diagram layouts. Coordinates are logical SVG pixels."""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field
from itertools import islice, permutations, product
from math import ceil
import re

from PIL import ImageFont


@dataclass(frozen=True)
class Rect:
    x: float
    y: float
    w: float
    h: float

    @property
    def right(self):
        return self.x + self.w

    @property
    def bottom(self):
        return self.y + self.h

    @property
    def cx(self):
        return self.x + self.w / 2

    @property
    def cy(self):
        return self.y + self.h / 2

    def expand(self, pad):
        return Rect(self.x - pad, self.y - pad, self.w + 2 * pad, self.h + 2 * pad)

    def touches(self, other):
        return (
            self.x <= other.right
            and other.x <= self.right
            and self.y <= other.bottom
            and other.y <= self.bottom
        )


def bounds(a, b):
    return Rect(min(a[0], b[0]), min(a[1], b[1]), abs(b[0] - a[0]), abs(b[1] - a[1]))


def uml_member(row):
    name, value = row["id"], row["label"]
    if name.endswith("()") and value.startswith("async ("):
        return "async " + name[:-2] + value[6:]
    if name.endswith("()") and value.startswith("("):
        return name[:-2] + value
    return f"{name}: {value}"


@dataclass
class Scene:
    frames: list = field(default_factory=list)
    boxes: list = field(default_factory=list)
    lines: list = field(default_factory=list)
    labels: list = field(default_factory=list)
    icons: list = field(default_factory=list)
    outlines: list = field(default_factory=list)


class Layout:
    def __init__(self, model, theme, assets):
        self.model = model
        self.theme = theme
        self.font = ImageFont.truetype(
            str(assets / theme["font"]),
            theme["font_size"],
            layout_engine=ImageFont.Layout.BASIC,
        )
        self.fonts = {
            role: self.font.font_variant(size=theme[size])
            for role, size in (
                ("detail", "detail_size"),
                ("caption", "caption_size"),
                ("title", "title_size"),
            )
        }
        self.fonts["body"] = self.font
        self.pad = theme["padding"]
        self.gap = theme["gap"]
        self.track = theme["track"]
        self.lh = theme["line_height"]
        self.scene = Scene()
        self.label_width = theme["class_label_width"] if model["kind"] == "class" else theme["label_width"]
        self.nodes = {n["id"]: n for n in model.get("nodes", [])}
        self.edges = model.get("edges", [])
        self.anchors = {}
        self.ports = {}
        self.enclosures = {}
        self.blocked = []
        self.routes = []
        self.size = {key: self.node_size(node) for key, node in self.nodes.items()}

    def width(self, text, style="body"):
        return ceil(self.fonts[style].getlength(text))

    def wrap(self, text, style="body"):
        # Prefer a word break and split an unbroken identifier only when necessary.
        result = []
        for paragraph in str(text).split("\n"):
            line = ""
            for char in paragraph:
                if line and self.width(line + char, style) > self.label_width:
                    prefix, space, suffix = (line + char).rpartition(" ")
                    if space:
                        result.append(prefix.rstrip())
                        line = suffix
                    else:
                        result.append(line.rstrip())
                        line = char.lstrip()
                else:
                    line += char
            result.append(line.rstrip())
        return result

    def extent(self, text, style="body"):
        lines = self.wrap(text, style)
        lh = self.theme["detail_height"] if style == "detail" else self.lh
        return max(self.width(line, style) for line in lines), len(lines) * lh

    def label(self, text, rect, style="body", align="middle", color=None):
        lines = self.wrap(text, style)
        lh = self.theme["detail_height"] if style == "detail" else self.lh
        start = rect.cy - (len(lines) - 1) * lh / 2
        x = {"start": rect.x, "middle": rect.cx, "end": rect.right}[align]
        for i, line in enumerate(lines):
            self.scene.labels.append((line, x, start + i * lh, style, align, color))

    def card_info(self, node):
        kind = self.model["kind"]
        role = None
        title = node["label"]
        detail = node.get("evidence") or ""
        if kind == "module-dependency":
            role = "module"
            match = re.fullmatch(
                r"(.+) \((?:app type: (app|webapi|worker)|(common|external))\)", title
            )
            if match:
                title, app_type, other = match.groups()
                role = app_type or other
        elif kind == "class":
            detail = ""  # Member and type evidence is listed in the companion Markdown.
        else:
            detail = detail.rsplit("/", 1)[-1]
        return role, title, detail

    def header_lines(self, node):
        role, title, detail = self.card_info(node)
        lines = []
        if role:
            label = {
                "app": "Frontend",
                "webapi": "Web API",
                "worker": "Worker",
                "common": "Common module",
                "external": "External system",
                "module": "Module",
            }[role]
            lines.append((label, "detail", role))
        lines.append((title, "body", None))
        if detail:
            lines.append((detail, "detail", None))
        return lines

    def header_size(self, node):
        width = 0
        lines = self.header_lines(node)
        height = 2 * self.pad + (len(lines) - 1) * self.theme["text_gap"]
        for value, style, role in lines:
            w, h = self.extent(value, style)
            indent = self.theme["icon_size"] + self.theme["inline_gap"] if role else 0
            width = max(width, indent + w)
            height += h
        return max(self.theme["min_width"], width + 2 * self.pad), height

    def node_size(self, node):
        w, h = self.header_size(node)
        rows = node.get("rows", [])
        if rows and node.get("shape") == "class":
            sizes = [self.extent(uml_member(row), "caption") for row in rows]
            w = max(w, max(width for width, _ in sizes) + 2 * self.pad)
            h += sum(height + self.theme["inline_gap"] for _, height in sizes)
        elif rows:
            key_w = max(self.extent(r["id"], "caption")[0] for r in rows)
            val_w = max(self.extent(r["label"], "detail")[0] for r in rows)
            w = max(w, key_w + val_w + 3 * self.pad)
            h += sum(self.row_height(r) for r in rows)
        return w, h

    def row_height(self, row):
        return (
            max(
                self.extent(row["id"], "caption")[1],
                self.extent(row["label"], "detail")[1],
            )
            + self.pad
        )

    def card_header(self, node, rect):
        x, y = rect.x + self.pad, rect.y + self.pad
        for value, style, role in self.header_lines(node):
            _, height = self.extent(value, style)
            indent = 0
            if role:
                icon = self.theme["icon_size"]
                self.scene.icons.append((role, x, y + (height - icon) / 2))
                indent = icon + self.theme["inline_gap"]
            self.label(value, Rect(x + indent, y, 0, height), style, "start", role)
            y += height + self.theme["text_gap"]

    def node(self, key, x, y):
        node = self.nodes[key]
        w, h = self.size[key]
        rect = Rect(x, y, w, h)
        self.anchors[key] = rect
        self.blocked.append(rect)
        self.scene.boxes.append((rect, "node"))
        height = self.header_size(node)[1]
        self.card_header(node, Rect(x, y, w, height))
        y += height
        if node.get("shape") == "class":
            for methods in (False, True):
                rows = [r for r in node["rows"] if r["id"].endswith("()") == methods]
                if rows:
                    self.scene.lines.append(([(x, y), (rect.right, y)], "border", False))
                for row in rows:
                    text = uml_member(row)
                    height = self.extent(text, "caption")[1] + self.theme["inline_gap"]
                    self.ports[key, row["id"]] = Rect(x, y, w, height)
                    self.label(text, Rect(x + self.pad, y, 0, height), "caption", "start")
                    y += height
            return
        for row in node.get("rows", []):
            height = self.row_height(row)
            self.scene.lines.append(([(x, y), (rect.right, y)], "border", False))
            self.ports[key, row["id"]] = Rect(x, y, w, height)
            self.label(row["id"], Rect(x + self.pad, y, 0, height), "caption", "start")
            self.label(
                row["label"], Rect(rect.right - self.pad, y, 0, height), "detail", "end"
            )
            y += height

    def layered(self, horizontal, tree=False):
        ranks_from = self.edges
        if self.model["kind"] == "class":
            ranks_from = [
                {"src": e["dst"], "dst": e["src"]} if e["label"] in {"extends", "implements"} else e
                for e in self.edges
            ]
        layers = graph_layers(self.nodes, ranks_from, expand_cycles=not tree)
        axis = 0 if horizontal else 1
        ranks = {key: i for i, level in enumerate(layers) for key in level}
        gaps = [self.gap] * len(layers)
        for edge in self.edges:
            first, last = sorted((ranks[edge["src"]], ranks[edge["dst"]]))
            if last > first and edge.get("label"):
                span = self.extent(edge["label"], "caption")[axis] + 2 * self.pad
                for i in range(first, last):
                    gaps[i] = max(gaps[i], ceil(span / (last - first)))
        if tree:
            self.tree(layers, gaps)
            return

        cross = 1 - axis
        breadth = [
            sum(self.size[k][cross] for k in level) + self.gap * (len(level) - 1)
            for level in layers
        ]
        pos = 0
        for level, total, gap in zip(layers, breadth, gaps):
            offset = (max(breadth) - total) / 2
            depth = max(self.size[k][axis] for k in level)
            for k in level:
                along = pos + (depth - self.size[k][axis]) / 2
                self.node(
                    k, along if horizontal else offset, offset if horizontal else along
                )
                offset += self.size[k][cross] + self.gap
            pos += depth + gap

    def tree(self, levels, gaps):
        depth = {k: i for i, level in enumerate(levels) for k in level}
        parents = defaultdict(set)
        for edge in self.edges:
            src, dst = edge["src"], edge["dst"]
            if depth[src] >= depth[dst]:
                raise ValueError(f"split tree diagram: cycle at {src} -> {dst}")
            parents[dst].add(src)
        children = defaultdict(list)
        roots = []
        for k in sorted(self.nodes):
            if parents[k]:
                # One primary parent controls placement. Route all evidenced edges.
                primary = min(parents[k], key=lambda p: (-depth[p], p))
                children[primary].append(k)
            else:
                roots.append(k)
        subtree = {}
        heights = []
        y = 0
        for level, gap in zip(levels, gaps):
            heights.append(y)
            y += max(self.size[k][1] for k in level) + gap
        for level in reversed(levels):
            for k in level:
                width = sum(subtree[c] for c in children[k]) + self.gap * (
                    len(children[k]) - 1
                )
                subtree[k] = max(self.size[k][0], width)

        def place(k, left):
            self.node(k, left + (subtree[k] - self.size[k][0]) / 2, heights[depth[k]])
            child_width = sum(subtree[c] for c in children[k]) + self.gap * (
                len(children[k]) - 1
            )
            left += (subtree[k] - child_width) / 2
            for child in children[k]:
                place(child, left)
                left += subtree[child] + self.gap

        left = 0
        for root in roots:
            place(root, left)
            left += subtree[root] + self.gap

    def containers(self, bands):
        children = defaultdict(list)
        for key, node in self.nodes.items():
            children[node.get("parent")].append(key)
        if bands and not any(n.get("parent") for n in self.nodes.values()):
            named = self.model.get("layers") or []
            levels = [layer["nodes"] for layer in named] or graph_layers(self.nodes, self.edges)
            icon, inline = self.theme["icon_size"], self.theme["inline_gap"]
            tag = max(icon, self.theme["detail_height"]) + self.pad / 2 if named else 0
            y = 0
            dims = [
                (
                    sum(self.size[k][0] for k in level) + self.gap * (len(level) - 1),
                    max(self.size[k][1] for k in level),
                )
                for level in levels
            ]
            band_width = max(w for w, _ in dims) + 2 * self.pad
            for layer in named:
                band_width = max(
                    band_width, self.extent(layer["label"], "detail")[0] + icon + inline + 2 * self.pad
                )
            for index, (level, (w, h)) in enumerate(zip(levels, dims)):
                self.scene.frames.append(
                    (
                        Rect(
                            0,
                            y,
                            band_width,
                            h + 2 * self.pad + tag,
                        ),
                        "group",
                    )
                )
                if named:
                    layer = named[index]
                    band = self.scene.frames[-1][0]
                    self.scene.outlines.append((band, layer["type"]))
                    top = y + self.pad / 2
                    self.scene.icons.append((layer["type"], self.pad, top + (tag - self.pad / 2 - icon) / 2))
                    name = Rect(self.pad + icon + inline, top, 0, tag - self.pad / 2)
                    self.label(layer["label"], name, "detail", "start", layer["type"])
                    self.blocked.append(
                        Rect(0, y, icon + inline + self.extent(layer["label"], "detail")[0] + 2 * self.pad, tag)
                    )
                x = (band_width - w) / 2
                for k in level:
                    self.node(k, x, y + tag + self.pad + (h - self.size[k][1]) / 2)
                    x += self.size[k][0] + self.gap
                # A fan-out needs room above and below the middle routing lane.
                captions = [
                    self.extent(e["label"], "caption")[1]
                    for e in self.edges
                    if e["src"] in level and e["dst"] not in level and e.get("label")
                ]
                gutter = (
                    max(
                        self.gap,
                        2
                        * (
                            max(captions) + (2 if len(captions) > 2 else 1) * self.track
                        ),
                    )
                    if len(captions) > 1
                    else self.gap
                )
                y += h + 2 * self.pad + tag + gutter
            return

        sizes = {}

        def measure(k):
            if k not in sizes:
                w, h = self.size[k]
                if children[k]:
                    inner = [measure(i) for i in children[k]]
                    w = max(
                        w,
                        sum(i[0] for i in inner)
                        + self.gap * (len(inner) - 1)
                        + 2 * self.pad,
                    )
                    h += max(i[1] for i in inner) + 2 * self.pad
                sizes[k] = w, h
            return sizes[k]

        def place(k, x, y, width=None):
            if not children[k]:
                self.node(k, x, y)
                return
            w, h = sizes[k]
            w = width or w
            header = Rect(x, y, w, self.size[k][1])
            self.enclosures[k] = Rect(x, y, w, h)
            self.scene.frames.extend(
                [(self.enclosures[k], "group"), (header, "header")]
            )
            self.blocked.append(header)
            self.anchors[k] = header
            self.card_header(self.nodes[k], header)
            inner_w = sum(sizes[c][0] for c in children[k]) + self.gap * (
                len(children[k]) - 1
            )
            x += (w - inner_w) / 2
            for child in children[k]:
                place(child, x, header.bottom + self.pad)
                x += sizes[child][0] + self.gap

        def root(k):
            while self.nodes[k].get("parent"):
                k = self.nodes[k]["parent"]
            return k

        roots = children[None]
        relations = [{"src": root(e["src"]), "dst": root(e["dst"])} for e in self.edges]
        for k in roots:
            measure(k)
        width = max(sizes[k][0] for k in roots)
        y = 0
        for level in graph_layers(roots, relations):
            for k in level:
                stretch = bands and children[k]
                place(
                    k,
                    0 if stretch else (width - sizes[k][0]) / 2,
                    y,
                    width if stretch else None,
                )
                y += sizes[k][1] + self.gap

    def sequence(self):
        keys = list(self.nodes)
        sizes = [self.extent(e["label"], "caption") for e in self.edges]
        centers = {}
        for i, key in enumerate(keys):
            width = self.size[key][0]
            pos = (
                width / 2
                if i == 0
                else centers[keys[i - 1]]
                + (self.size[keys[i - 1]][0] + width) / 2
                + self.pad
            )
            for edge, (w, _) in zip(self.edges, sizes):
                ends = (edge["src"], edge["dst"])
                if key in ends:
                    peer = ends[1] if key == ends[0] else ends[0]
                    if peer in centers:
                        pos = max(pos, centers[peer] + w + 2 * self.pad)
            centers[key] = pos
            self.node(key, pos - width / 2, 0)
        y = max((b.bottom for b in self.anchors.values()), default=0)
        for edge in self.edges:
            a, b = [self.anchors[edge[name]].cx for name in ("src", "dst")]
            label = edge.get("label", "")
            w, h = self.extent(label, "caption")
            y += max(self.gap, h + self.pad)
            if a == b:
                end = a + max(self.gap, w + 2 * self.pad)
                pts = [
                    (a, y),
                    (end, y),
                    (end, y + self.track * 2),
                    (a, y + self.track * 2),
                ]
            else:
                end = b
                pts = [(a, y), (b, y)]
            if label:
                # A message may pass intermediate lifelines; mask them behind its text.
                label_box = Rect((a + end - w) / 2, y - h - self.track / 2, w, h)
                self.scene.boxes.append(
                    (label_box.expand(self.track / 4), "background")
                )
                self.label(label, label_box, "caption")
            self.scene.lines.append((pts, "edge", True))
            y = pts[-1][1]
        y += self.pad
        for b in self.anchors.values():
            self.scene.lines.insert(0, ([(b.cx, b.bottom), (b.cx, y)], "guide", False))

    def timing(self):
        lanes = self.model["lanes"]
        events = [e for lane in lanes for e in lane["events"]]
        if not events:
            raise ValueError("timing requires events")
        low = min(e["start_ms"] for e in events)
        high = max(low + 1, max(e["end_ms"] for e in events))
        lane_labels = [
            lane["label"] + ("\n(relative)" if lane.get("relative") else "")
            for lane in lanes
        ]
        name_w = max(self.extent(s)[0] for s in lane_labels) + 2 * self.pad
        x0 = name_w + self.pad
        tick_width = max(self.extent(f"{t} ms")[0] for t in (low, high))
        width = max(self.theme["time_width"], 5 * (tick_width + self.pad))

        def position(t):
            return x0 + ((t - low) * width) / (high - low)

        tick_x = []
        # Use exact millisecond values, including for sub-five-millisecond extents.
        ticks = sorted(
            {low, high, *(low + ((high - low) * i) // 4 for i in range(1, 4))}
        )
        for t in ticks:
            x = position(t)
            self.label(f"{t} ms", Rect(x, 0, 0, self.lh), "caption")
            tick_x.append(x)
        y = self.lh + self.pad

        def event_text(e):
            duration = f"{e['end_ms'] - e['start_ms']} ms"
            if re.search(rf"(?<![\d.]){duration}\b", e["label"]):
                return e["label"]
            return f"{e['label']} · {duration}"

        for lane, name in zip(lanes, lane_labels):
            bottom = y
            row_ends = []
            event_h = max(
                (self.extent(event_text(e), "caption")[1] for e in lane["events"]),
                default=self.lh,
            )
            stride = event_h + 2 * self.pad + self.track
            for e in sorted(
                lane["events"], key=lambda i: (i["start_ms"], i["end_ms"], i["id"])
            ):
                x = position(e["start_ms"])
                end = position(e["end_ms"])
                w, h = self.extent(event_text(e), "caption")
                left = max(x0, min((x + end - w) / 2, x0 + width - w))
                row = next(
                    (
                        i
                        for i, right in enumerate(row_ends)
                        if right + self.pad < min(left, x)
                    ),
                    len(row_ends),
                )
                if row == len(row_ends):
                    row_ends.append(0)
                row_ends[row] = max(end, left + w)
                top = y + self.pad + row * stride
                event_label = Rect(left, top, w, h)
                self.scene.boxes.append(
                    (event_label.expand(self.track / 4), "lane_mask")
                )
                self.label(event_text(e), event_label, "caption")
                bar = Rect(
                    x,
                    top + event_h + self.track / 2,
                    max(self.theme["stroke_width"], end - x),
                    self.track,
                )
                self.scene.boxes.append((bar, "accent"))
                bottom = max(bottom, top + stride)
            bottom = max(bottom, y + self.extent(name)[1] + 2 * self.pad)
            self.scene.frames.append(
                (Rect(0, y, x0 + width + self.pad, bottom - y), "group")
            )
            self.label(
                name,
                Rect(self.pad, y, name_w - 2 * self.pad, bottom - y),
                align="start",
            )
            y = bottom + self.track
        for x in tick_x:
            self.scene.lines.insert(
                0, ([(x, self.lh), (x, y - self.track)], "guide", False)
            )

    def route(self, edge, horizontal):
        src, dst = edge["src"], edge["dst"]
        # External links attach to the outline. A link to a descendant uses the
        # container header as its internal endpoint.
        endpoints = {
            self.anchors[key]: self.enclosures[key]
            for key, peer in ((src, dst), (dst, src))
            if key in self.enclosures and not peer.startswith(key + ".")
        }
        a, b = (
            endpoints.get(self.anchors[key], self.anchors[key]) for key in (src, dst)
        )
        pa = self.ports.get((src, edge.get("src_port")), a)
        pb = self.ports.get((dst, edge.get("dst_port")), b)
        x_sides = ("R", "L") if a.cx <= b.cx else ("L", "R")
        y_sides = ("B", "T") if a.cy <= b.cy else ("T", "B")
        primary, secondary = (x_sides, y_sides) if horizontal else (y_sides, x_sides)
        if a == b:
            primary, secondary = ("R", "T"), ("B", "L")
        side_pairs = [
            primary,
            secondary,
            (primary[0], secondary[1]),
            (secondary[0], primary[1]),
        ]
        side_pairs.extend(
            (s, d) for s in "RLBT" for d in "LRBT" if (s, d) not in side_pairs
        )
        track = self.track
        lead = 2 * track
        leaves_band = self.model["kind"] == "component" and b.y >= a.bottom
        groups = [frame for frame, kind in self.scene.frames if kind == "group"]
        # A containing band can be entered or exited. An unrelated band is an obstacle.
        solids = [
            *(endpoints.get(r, r) for r in self.blocked),
            *(f for f in groups if not f.touches(a) and not f.touches(b)),
        ]
        obstacles = [(r, r.expand(track)) for r in solids]
        reserve = [r.expand(track / 2) for r in self.routes]
        borders = [
            side
            for frame in groups
            for side in (
                Rect(frame.x, frame.y, frame.w, 0),
                Rect(frame.x, frame.bottom, frame.w, 0),
                Rect(frame.x, frame.y, 0, frame.h),
                Rect(frame.right, frame.y, 0, frame.h),
            )
        ]
        label = edge.get("label", "")
        size = self.extent(label, "caption")
        xtracks = sorted({v for r in solids for v in (r.x - lead, r.right + lead)})
        ytracks = sorted({v for r in solids for v in (r.y - lead, r.bottom + lead)})
        # Outer tracks also leave room for labels on parallel relations and loops.
        for _ in range(2):
            xtracks = [xtracks[0] - self.gap, *xtracks, xtracks[-1] + self.gap]
            ytracks = [ytracks[0] - self.gap, *ytracks, ytracks[-1] + self.gap]

        def anchors(r, side, peer, peer_side):
            dx, dy = {"R": (1, 0), "L": (-1, 0), "B": (0, 1), "T": (0, -1)}[side]

            # A table row's side is straight. The arrow must fit its row, while a
            # whole-card port must also stay clear of the rounded corner.
            def spare_space(rect):
                whole_card = rect == a or rect == b
                inset = self.theme["arrow_size"] / 2 + (
                    self.theme["radius"] if whole_card else self.theme["stroke_width"]
                )
                return (rect.h if dx else rect.w) / 2 - inset

            spare = spare_space(r)
            offsets = [0]
            if spare > track / 2:
                delta = min(track, spare)
                offsets += [-delta, delta]
                if leaves_band and spare > 2 * track:
                    offsets += [-spare, spare]
            if (side, peer_side) in (("L", "R"), ("R", "L"), ("T", "B"), ("B", "T")):
                center, other = (r.cy, peer.cy) if dx else (r.cx, peer.cx)
                peer_spare = spare_space(peer)
                low, high = (
                    max(center - spare, other - peer_spare),
                    min(center + spare, other + peer_spare),
                )
                if low <= high:
                    offsets.insert(0, (low + high) / 2 - center)
            for offset in dict.fromkeys(offsets):
                p = (
                    r.cx + dx * r.w / 2 + (offset if dy else 0),
                    r.cy + dy * r.h / 2 + (offset if dx else 0),
                )
                # For a bypass, turn halfway to the next card on this ray.
                # Also consider the peer's rank when the two ports are staggered.
                distances = []
                for box in (*self.anchors.values(), peer):
                    if dx and (box == peer or box.y <= p[1] <= box.bottom):
                        distance = box.x - p[0] if dx > 0 else p[0] - box.right
                    elif dy and (box == peer or box.x <= p[0] <= box.right):
                        distance = box.y - p[1] if dy > 0 else p[1] - box.bottom
                    else:
                        continue
                    if distance > 0:
                        distances.append(distance)
                ideal = max(lead, min(distances, default=2 * lead) / 2)
                for reach in dict.fromkeys((ideal, lead)):
                    q = p[0] + dx * reach, p[1] + dy * reach
                    if not any(bounds(p, q).touches(old) for old in reserve):
                        yield p, q, ideal

        center_x = (
            min(r.x for r in self.anchors.values())
            + max(r.right for r in self.anchors.values())
        ) / 2

        def label_space(segments):
            w, h = size
            for segment in sorted(segments, key=lambda r: -(r.w + r.h)):
                # Keep text next to its line and away from arrowheads and bends.
                if segment.w >= max(track, w / 2):
                    places = [
                        Rect(segment.cx - w / 2, y, w, h)
                        for y in (segment.y - h - track / 2, segment.y + track / 2)
                    ]
                elif segment.h >= h:
                    places = [
                        Rect(x, segment.cy - h / 2, w, h)
                        for x in (segment.x + track / 2, segment.x - w - track / 2)
                    ]
                    if segment.x < center_x:
                        places.reverse()
                    # Keep the middle of a fork free for its branches.
                    if (
                        len(segments) == 1
                        and sum(e["src"] == src for e in self.edges) > 2
                    ):
                        shift = segment.h / 4 if b.cy > a.cy else -segment.h / 4
                        places = [Rect(r.x, r.y + shift, w, h) for r in places] + places
                else:
                    places = []
                for r in places:
                    if (
                        not any(r.touches(o) for _, o in obstacles)
                        and not any(r.touches(border) for border in borders)
                        and not any(r.touches(o) for o in reserve)
                        and not any(r.touches(o) for o in segments)
                    ):
                        return r
            return None

        # Rank geometry before collision tests. Equal-length doglegs should turn in
        # the middle of the corridor, leaving equal straight runs at both cards.
        candidates = {}
        # Layer bands have an explicit gutter for downward branches.
        face_penalty = 3 * self.gap if leaves_band else self.gap
        for outgoing, incoming in side_pairs:
            if pa != a and outgoing in "BT" or pb != b and incoming in "BT":
                continue
            side_cost = face_penalty * (
                (outgoing != primary[0]) + (incoming != primary[1])
            )
            for start, u, exit_run in anchors(pa, outgoing, pb, incoming):
                for end, v, entry_run in anchors(pb, incoming, pa, outgoing):
                    if start == end:
                        continue
                    offset = (
                        abs(start[1] - pa.cy)
                        if outgoing in "RL"
                        else abs(start[0] - pa.cx)
                    )
                    offset += (
                        abs(end[1] - pb.cy) if incoming in "RL" else abs(end[0] - pb.cx)
                    )
                    # Facing ports can share a short straight line even when their
                    # normal bend clearances overlap (e.g. a parent and its child).
                    dx, dy = end[0] - start[0], end[1] - start[1]
                    if (dx == 0 or dy == 0) and abs(dx) + abs(dy) >= self.theme[
                        "arrow_size"
                    ]:
                        leaves = dx * (u[0] - start[0]) + dy * (u[1] - start[1]) > 0
                        enters = dx * (v[0] - end[0]) + dy * (v[1] - end[1]) < 0
                        if leaves and enters:
                            candidates[start, end] = (
                                abs(dx) + abs(dy) + offset + side_cost
                            )
                    for middle in elbows(u, v, xtracks, ytracks):
                        pts = tuple(simplify([start, u, *middle, v, end]))
                        if not pts or pts in candidates:
                            continue
                        lengths = [
                            abs(x1 - x2) + abs(y1 - y2)
                            for (x1, y1), (x2, y2) in zip(pts, pts[1:])
                        ]
                        if min(lengths) < track or min(lengths[0], lengths[-1]) < lead:
                            continue
                        bends = len(pts) - 2
                        balance = abs(lengths[0] - lengths[-1]) / 2 if bends == 2 else 0
                        score = (
                            sum(lengths)
                            + lead * bends
                            + offset
                            + side_cost
                            + balance
                            + max(0, exit_run - lengths[0])
                            + max(0, entry_run - lengths[-1])
                        )
                        candidates[pts] = score

        for pts in sorted(candidates, key=candidates.get):
            segments = [bounds(i, j) for i, j in zip(pts, pts[1:])]
            if any(
                segment.touches(border.expand(self.theme["stroke_width"]))
                for segment in segments
                for border in borders
                if (segment.w == 0) == (border.w == 0)
            ):
                continue
            if any(segment.touches(old) for segment in segments for old in reserve):
                continue
            if any(
                segment.touches(block)
                for i, segment in enumerate(segments)
                for original, block in obstacles
                if not (
                    i == 0 and original == a or i == len(segments) - 1 and original == b
                )
            ):
                continue
            if any(
                segment.touches(prior)
                for i, segment in enumerate(segments)
                for prior in segments[: max(0, i - 1)]
            ):
                continue
            location = label_space(segments) if label else None
            if label and location is None:
                continue
            relation = "edge"
            if self.model["kind"] == "class" and label in {"extends", "implements", "depends on"}:
                relation = label
            self.scene.lines.append((pts, relation, True))
            self.routes.extend(segments)
            if label:
                self.label(label, location, "caption")
                self.blocked.append(location.expand(self.theme["inline_gap"]))
            return
        raise ValueError(
            f"split diagram: cannot route {src} -> {dst} ({label}) without overlap"
        )

    def run(self):
        kind = self.model["kind"]
        if kind == "timing":
            self.timing()
        elif kind == "sequence":
            self.sequence()
        else:
            tree = kind in ("route-map", "component-tree")
            horizontal = kind not in (
                "component",
                "deployment",
                "class",
                "route-map",
                "component-tree",
            )
            if kind in ("deployment", "component"):
                self.containers(kind == "component")
            else:
                self.layered(horizontal, tree)
            for edge in self.edges:
                self.route(edge, horizontal)
        return self.scene


def arrange(model, theme, assets, attempts=400):
    """Lay out the model; for declared layers, search node orders until every edge routes."""
    first = None
    orders = product(*(permutations(layer["nodes"]) for layer in model.get("layers") or []))
    for order in islice(orders, attempts):
        candidate = dict(model)
        if order:
            candidate["layers"] = [
                dict(layer, nodes=list(nodes)) for layer, nodes in zip(model["layers"], order)
            ]
        layout = Layout(candidate, theme, assets)
        try:
            return layout, layout.run()
        except ValueError as err:
            first = first or err
            if not str(err).startswith("split diagram"):
                break
    raise first


def graph_layers(nodes, edges, expand_cycles=False):
    """Rank the SCC DAG by longest path, reserving space for each cyclic component."""
    adjacent = {k: set() for k in nodes}
    for edge in edges:
        adjacent[edge["src"]].add(edge["dst"])

    def reachable(start):
        seen, pending = {start}, [start]
        while pending:
            for child in adjacent[pending.pop()] - seen:
                seen.add(child)
                pending.append(child)
        return seen

    reach = {k: reachable(k) for k in nodes}
    group = {k: min(i for i in reach[k] if k in reach[i]) for k in nodes}
    parents, entries = defaultdict(set), defaultdict(set)
    for k, children in adjacent.items():
        for i in children:
            if group[k] != group[i]:
                parents[group[i]].add(group[k])
                entries[group[i]].add(i)

    widths = defaultdict(lambda: 1)
    offsets = defaultdict(int)
    if expand_cycles:
        for component in sorted(set(group.values())):
            # An incoming edge identifies an entry. A closed cycle starts at its lowest ID.
            start = min(entries[component], default=component)
            pending, order = [start], []
            while pending:
                k = pending.pop()
                if k not in order:
                    order.append(k)
                    pending.extend(
                        n
                        for n in sorted(adjacent[k], reverse=True)
                        if group[n] == component
                    )
            widths[component] = len(order)
            offsets.update({k: i for i, k in enumerate(order)})
    depths = {}

    def depth(key):
        if key not in depths:
            depths[key] = max((depth(p) + widths[p] for p in parents[key]), default=0)
        return depths[key]

    levels = defaultdict(list)
    ranks = {k: depth(group[k]) + offsets[k] for k in nodes}
    for key, rank in ranks.items():
        levels[rank].append(key)
    layers = [sorted(levels[i]) for i in sorted(levels)]
    positions = {k: i for layer in layers for i, k in enumerate(layer)}
    previous, following = defaultdict(set), defaultdict(set)
    for k, children in adjacent.items():
        for child in children:
            if ranks[k] < ranks[child]:
                previous[child].add(k)
                following[k].add(child)
    # Fixed forward/backward barycenter sweeps; IDs break exact ties.
    for order, neighbors in ((layers, previous), (reversed(layers), following)):
        for layer in order:

            def center(k):
                ns = neighbors[k]
                return (
                    sum(positions[n] for n in ns) / len(ns) if ns else positions[k],
                    k,
                )

            layer.sort(key=center)
            positions.update({k: i for i, k in enumerate(layer)})
    return layers


def simplify(points):
    cleaned = []
    for p in points:
        if cleaned and cleaned[-1] == p:
            continue
        if len(cleaned) > 1:
            a, b = cleaned[-2:]
            if a[0] == b[0] == p[0] or a[1] == b[1] == p[1]:
                if (b[0] - a[0]) * (p[0] - b[0]) + (b[1] - a[1]) * (p[1] - b[1]) < 0:
                    return []
                cleaned.pop()
        cleaned.append(p)
    return cleaned


def elbows(u, v, xtracks, ytracks):
    ux, uy = u
    vx, vy = v
    if ux == vx or uy == vy:
        yield []
    yield [(vx, uy)]
    yield [(ux, vy)]
    for x in [(ux + vx) / 2, *sorted(xtracks, key=lambda x: abs(x - (ux + vx) / 2))]:
        yield [(x, uy), (x, vy)]
    for y in [(uy + vy) / 2, *sorted(ytracks, key=lambda y: abs(y - (uy + vy) / 2))]:
        yield [(ux, y), (vx, y)]
