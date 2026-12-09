"""Render the validated diagram model to a self-contained SVG and its PNG."""

from __future__ import annotations

import base64
import math
import os
from pathlib import Path
import subprocess
import tempfile
import xml.etree.ElementTree as ET

import yaml

from layout import Rect, arrange
from validate import TITLES

ASSETS = Path(__file__).resolve().parent.parent / "assets"


def number(value):
    return f"{value:.3f}".rstrip("0").rstrip(".") or "0"


def element(parent, tag, **attrs):
    return ET.SubElement(
        parent,
        tag,
        {
            key.replace("_", "-"): number(val) if isinstance(val, (int, float)) else val
            for key, val in attrs.items()
        },
    )


# 24-unit symbols are selected from the source shape or diagram role.
SYMBOLS = {
    "app": "M3 4h18v15H3z M3 8h18 M8 22h8",
    "webapi": "M8 5 3 12l5 7 M16 5l5 7-5 7 M14 3l-4 18",
    "worker": "M14 2 5 14h6l-1 8 9-13h-6z",
    "common": "M3 7l9-5 9 5v10l-9 5-9-5z M3 7l9 5 9-5 M12 12v10",
    "external": "M12 5H4v15h15v-8 M13 3h8v8 M21 3l-11 11",
    "module": "M3 6h7l2 3h9v11H3z",
    "application": "M12 3v6 M12 9 5 15 M12 9l7 6 M3 15h4v5H3z M17 15h4v5h-4z M10 3h4",
    "presentation": "M3 5h18v14H3z M3 9h18 M7 13h5",
    "business": "M12 3l9 5v8l-9 5-9-5V8z M12 12l9-4 M12 12 3 8 M12 12v9",
    "domain": "M12 3 3 8l9 5 9-5z M3 12l9 5 9-5 M3 16l9 5 9-5",
    "infra": "M7 18a4 4 0 0 1 0-8 5 5 0 0 1 10 0 4 4 0 0 1 0 8z",
}


def svg(layout, scene):
    theme = layout.theme
    colors = theme["colors"]
    areas = [r for r, _ in scene.frames + scene.boxes]
    for pts, _, _ in scene.lines:
        areas.extend(Rect(x, y, 0, 0) for x, y in pts)
    for text, x, y, style, align, _ in scene.labels:
        w = layout.width(text, style)
        left = {"middle": x - w / 2, "start": x, "end": x - w}[align]
        areas.append(Rect(left, y - layout.lh / 2, w, layout.lh))
    if not areas:
        raise ValueError("empty diagram")
    margin = theme["margin"]
    x0 = math.floor(min(b.x for b in areas)) - margin
    y0 = math.floor(min(b.y for b in areas)) - margin
    w = math.ceil(max(b.right for b in areas)) + margin - x0
    h = math.ceil(max(b.bottom for b in areas)) + margin - y0
    kind = layout.model["kind"]
    heading = layout.model.get("title") or TITLES[kind]
    if kind == "sequence":
        summary = f"참여자 {len(layout.nodes)}  ·  메시지 {len(layout.edges)}"
    elif kind == "timing":
        lanes = layout.model["lanes"]
        summary = (
            f"레인 {len(lanes)}  ·  구간 {sum(len(lane['events']) for lane in lanes)}"
        )
    else:
        summary = f"노드 {len(layout.nodes)}  ·  연결 {len(layout.edges)}"
    header_h = layout.lh + 2 * layout.pad
    header_width = (
        layout.width(heading, "title") + layout.width(summary, "detail") + 3 * margin
    )
    if header_width > w:
        x0 -= (header_width - w) // 2
        w = header_width
    y0 -= header_h
    h += header_h
    root = ET.Element(
        "svg",
        xmlns="http://www.w3.org/2000/svg",
        width=str(w),
        height=str(h),
        viewBox=f"{x0} {y0} {w} {h}",
        role="img",
    )
    element(root, "title").text = heading
    defs = element(root, "defs")
    family = layout.font.getname()[0]
    encoded = base64.b64encode((ASSETS / theme["font"]).read_bytes()).decode("ascii")
    element(defs, "style").text = (
        "@font-face{font-family:DiagramFace;src:url(data:font/ttf;base64,"
        + encoded
        + ") format('truetype')}"
    )
    size = theme["arrow_size"]
    marker = element(
        defs,
        "marker",
        id="direction",
        markerWidth=size,
        markerHeight=size,
        markerUnits="userSpaceOnUse",
        refX=size,
        refY=size / 2,
        orient="auto",
    )
    element(
        marker, "path", d=f"M0,0 L{size},{size / 2} L0,{size} Z", fill=colors["edge"]
    )
    if any(kind in {"extends", "implements"} for _, kind, _ in scene.lines):
        side = size * 1.5
        triangle = element(defs, "marker", id="generalization", markerWidth=side + 2,
                           markerHeight=side + 2, markerUnits="userSpaceOnUse",
                           refX=side + 1, refY=side / 2 + 1, orient="auto")
        element(triangle, "path", d=f"M1,1 L{side + 1},{side / 2 + 1} L1,{side + 1} Z",
                fill=colors["background"], stroke=colors["edge"])
    element(root, "rect", x=x0, y=y0, width=w, height=h, fill=colors["background"])

    family_names = f"DiagramFace, {family}"

    def draw_text(parent, value, x, cy, style, align, ink, strong=False):
        font = layout.fonts[style]
        ascent, descent = font.getmetrics()
        attrs = (
            {"stroke": ink, "stroke_width": 0.35, "paint_order": "stroke"}
            if strong
            else {}
        )
        element(
            parent,
            "text",
            x=x,
            y=cy + (ascent - descent) / 2,
            font_family=family_names,
            font_size=font.size,
            text_anchor=align,
            fill=ink,
            **attrs,
        ).text = value

    element(root, "rect", x=x0, y=y0, width=w, height=header_h, fill=colors["group"])
    draw_text(
        root,
        heading,
        x0 + margin,
        y0 + header_h / 2,
        "title",
        "start",
        colors["text"],
        True,
    )
    draw_text(
        root,
        summary,
        x0 + w - margin,
        y0 + header_h / 2,
        "detail",
        "end",
        colors["muted"],
    )
    element(root, "path", d=f"M{x0} {y0 + header_h - 0.5}h{w}", stroke=colors["border"])

    def rect(r, kind):
        border = kind not in ("background", "accent", "lane_mask")
        fill = colors["group" if kind == "lane_mask" else kind]
        element(
            root,
            "rect",
            x=r.x,
            y=r.y,
            width=r.w,
            height=r.h,
            rx={"node": theme["radius"], "group": theme["panel_radius"]}.get(kind, 0),
            fill=fill,
            stroke=colors["border"] if border else "none",
            stroke_width=theme["stroke_width"],
        )

    def line(pts, kind, arrow):
        attrs = {}
        if arrow:
            attrs["marker_end"] = "url(#generalization)" if kind in {"extends", "implements"} else "url(#direction)"
        if kind in {"guide", "implements", "depends on"}:
            attrs["stroke_dasharray"] = (
                f"{number(theme['track'] / 2)} {number(theme['track'] / 2)}"
            )
        element(
            root,
            "polyline",
            points=" ".join(f"{number(x)},{number(y)}" for x, y in pts),
            fill="none",
            stroke=colors["edge" if arrow else kind],
            stroke_width=theme["stroke_width"],
            stroke_linejoin="round",
            **attrs,
        )

    for r, kind in scene.frames:
        rect(r, kind)
    for r, role in scene.outlines:
        element(root, "rect", x=r.x, y=r.y, width=r.w, height=r.h, rx=theme["panel_radius"],
                fill="none", stroke=theme["roles"][role], stroke_width=theme["stroke_width"])
    for pts, kind, arrow in scene.lines:
        if kind == "guide":
            line(pts, kind, arrow)
    for r, kind in scene.boxes:
        rect(r, kind)
    for pts, kind, arrow in scene.lines:
        if kind != "guide":
            line(pts, kind, arrow)
    for role, x, y in scene.icons:
        size = theme["icon_size"]
        tint = theme["roles"][role]
        icon = element(root, "g", transform=f"translate({number(x)} {number(y)})")
        scale = size / 24
        element(
            icon,
            "path",
            d=SYMBOLS[role],
            transform=f"scale({number(scale)})",
            fill="none",
            stroke=tint,
            stroke_width=2,
            stroke_linejoin="round",
            stroke_linecap="round",
        )
    group = element(root, "g")
    for value, x, cy, style, align, color in scene.labels:
        ink = (
            theme["roles"][color]
            if color
            else colors["muted" if style == "detail" else "text"]
        )
        draw_text(group, value, x, cy, style, align, ink, strong=style == "body")
    return root, h - header_h


def render_diagram(model, svg_path: Path, png_path: Path):
    theme = yaml.safe_load((ASSETS / "theme.yaml").read_text(encoding="utf-8"))
    layout, scene = arrange(model, theme, ASSETS)
    root, drawing_height = svg(layout, scene)
    source = ET.tostring(root, encoding="utf-8", xml_declaration=True)
    with tempfile.TemporaryDirectory() as directory:
        # librsvg uses the native font stack. Give fontconfig only our bundled face.
        conf = ET.Element("fontconfig")
        element(conf, "dir").text = str(ASSETS)
        element(conf, "cachedir").text = directory
        config_path = Path(directory) / "fonts.conf"
        ET.ElementTree(conf).write(config_path, encoding="utf-8", xml_declaration=True)
        env = dict(
            os.environ, FONTCONFIG_FILE=str(config_path), FONTCONFIG_PATH=directory
        )
        try:
            png = subprocess.run(
                ["rsvg-convert", "--format=png", "--zoom", str(theme["png_zoom"])],
                input=source,
                capture_output=True,
                env=env,
                check=True,
            ).stdout
        except FileNotFoundError as exc:
            raise ValueError("rsvg-convert is required to render PNG") from exc
        except subprocess.CalledProcessError as exc:
            raise ValueError(
                "rsvg-convert: " + exc.stderr.decode(errors="replace").strip()
            ) from exc
    Path(svg_path).write_bytes(source)
    Path(png_path).write_bytes(png)
    return int(root.attrib["width"]), int(root.attrib["height"]), drawing_height
