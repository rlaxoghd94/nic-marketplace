"""Read the documented repo-diagrams subset after D2's own compiler accepts it."""

import re
import subprocess
import tempfile

DIRECTIONS = {
    "module-dependency": "right", "data-flow": "right", "state-flow": "right",
    "erd": "right", "state-machine": "right", "class": "down", "component": "down",
    "route-map": "down", "component-tree": "down", "deployment": "down",
}

ID = r"[A-Za-z_][A-Za-z0-9_-]*"
MEMBER = rf"{ID}(?:\(\))?"
PATH = rf"(?:{ID}\.)*{MEMBER}"
QUOTED = r'"((?:[^"\\]|\\["\\])*)"'
NODE = re.compile(rf"({MEMBER}):\s*{QUOTED}\s*\{{")
EDGE = re.compile(rf"({PATH})\s*->\s*({PATH}):\s*{QUOTED}\s*\{{")
TOOLTIP = re.compile(rf"tooltip:\s*{QUOTED}")
SHAPE = re.compile(r"shape:\s*(rectangle|class|sql-table)")
LAYER_TYPES = ("application", "presentation", "business", "domain", "infra")
LAYER = re.compile(rf"({'|'.join(LAYER_TYPES)})\s+{QUOTED}\s*=\s*({ID}(?:\s*,\s*{ID})*)")
RESERVED = set("""
_ 3d animated arrowhead bold border-radius class classes constraint direction
double-border fill fill-pattern font font-color font-size height icon italic label
layers level link multiple near opacity scenarios shadow shape source-arrowhead
steps stroke stroke-dash stroke-width style target-arrowhead tooltip vars width
grid-rows grid-columns grid-gap horizontal-gap vertical-gap top left
""".split())


def _value(raw, line):
    value = re.sub(r'\\(["\\])', r'\1', raw)
    if not value.strip() or any(ord(c) < 32 for c in value):
        raise ValueError(f"line {line}: expected nonempty, single-line text")
    return value


def _compile(source):
    # validate runs the D2 compiler without rendering or fetching image assets.
    with tempfile.TemporaryDirectory() as cwd:
        try:
            result = subprocess.run(
                ["d2", "validate", "--allow-local-files=false", "-"], input=source,
                text=True, cwd=cwd, capture_output=True, timeout=30,
            )
        except FileNotFoundError as err:
            raise ValueError("D2 CLI missing; install d2 to compile this source") from err
        except subprocess.TimeoutExpired as err:
            raise ValueError("D2 compilation exceeded 30 seconds") from err
    if result.returncode:
        raise ValueError("D2 compilation failed: " + (result.stderr or result.stdout).strip())


def parse_d2(source, kind):
    _compile(source)
    root = {"children": []}
    stack = [root]
    edges = []
    header = "shape: sequence-diagram" if kind == "sequence" else f"direction: {DIRECTIONS[kind]}"
    seen_header = False
    title = None
    bindings = []
    layers = []
    for number, raw in enumerate(source.splitlines(), 1):
        line = raw.strip()
        if line.startswith("# title:"):
            if title is not None:
                raise ValueError(f"line {number}: duplicate diagram title")
            title = _value(line.removeprefix("# title:").strip(), number)
        if line.startswith("# binding:"):
            pair = line.removeprefix("# binding:").strip().split(" -> ")
            if kind != "component" or len(pair) != 2 or not all("#" in ref for ref in pair):
                raise ValueError(f"line {number}: component binding requires file#Contract -> file#Implementation")
            bindings.append(tuple(pair))
        if line.startswith("# layer:"):
            match = LAYER.fullmatch(line.removeprefix("# layer:").strip())
            if kind != "component" or not match:
                raise ValueError(
                    f"line {number}: component layer requires <{'|'.join(LAYER_TYPES)}> \"name\" = id, id"
                )
            layers.append({"type": match[1], "label": _value(match[2], number),
                           "nodes": [key.strip() for key in match[3].split(",")]})
        if not line or line.startswith("#"):
            continue
        block = stack[-1]
        if not seen_header:
            if line != header:
                raise ValueError(f"line {number}: {kind} requires '{header}'")
            seen_header = True
        elif line == "}":
            if block is root:
                raise ValueError(f"line {number}: unexpected closing brace")
            stack.pop()
        elif match := TOOLTIP.fullmatch(line):
            if block is root or "evidence" in block:
                raise ValueError(f"line {number}: misplaced or duplicate tooltip")
            block["evidence"] = _value(match[1], number)
        elif match := SHAPE.fullmatch(line):
            if block is root or "src" in block or "shape" in block:
                raise ValueError(f"line {number}: misplaced or duplicate shape")
            block["shape"] = match[1]
        elif match := EDGE.fullmatch(line):
            if block is not root:
                raise ValueError(f"line {number}: declare edges at the root with full endpoint IDs")
            edge = {"src": match[1], "dst": match[2], "label": _value(match[3], number)}
            edges.append(edge)
            stack.append(edge)
        elif match := NODE.fullmatch(line):
            if "src" in block or match[1].lower() in RESERVED:
                raise ValueError(f"line {number}: unsupported node or member '{match[1]}'")
            if any(child["id"] == match[1] for child in block["children"]):
                raise ValueError(f"line {number}: duplicate ID '{match[1]}'")
            child = {"id": match[1], "label": _value(match[2], number), "children": []}
            block["children"].append(child)
            stack.append(child)
        else:
            raise ValueError(f"line {number}: unsupported repo-diagrams syntax: {line}")
    if not seen_header or len(stack) != 1 or not root["children"]:
        raise ValueError(f"{kind} needs '{header}', closed blocks and at least one node")
    nodes = []
    endpoints = {}

    def add_node(block, parent):
        key = f"{parent}.{block['id']}" if parent else block["id"]
        if block["id"].endswith("()"):
            raise ValueError(f"{key}: methods belong inside a class")
        shape = block.get("shape", "rectangle")
        typed_shape = {"class": "class", "erd": "sql-table"}.get(kind)
        if shape != "rectangle" and shape != typed_shape:
            raise ValueError(f"{key}: {shape} shape is unsupported for {kind}")
        if typed_shape and shape == "rectangle" and not block["children"]:
            raise ValueError(f"{key}: {kind} leaf requires shape: {typed_shape}")
        if parent is not None and kind not in {"component", "deployment"}:
            raise ValueError(f"{key}: node containers are supported only for component and deployment")
        node = {"id": key, "parent": parent, "shape": shape, "label": block["label"],
                "evidence": block.get("evidence"), "rows": []}
        nodes.append(node)
        endpoints[key] = (key, None)
        for child in block["children"]:
            if shape == "rectangle":
                add_node(child, key)
            else:
                if "shape" in child or child["children"]:
                    raise ValueError(f"{key}.{child['id']}: a member can contain only its tooltip")
                if shape != "class" and child["id"].endswith("()"):
                    raise ValueError(f"{key}.{child['id']}: methods belong inside a class")
                row = {"id": child["id"], "label": child["label"], "evidence": child.get("evidence")}
                node["rows"].append(row)
                endpoints[f"{key}.{row['id']}"] = (key, row["id"])

    for block in root["children"]:
        add_node(block, None)
    for edge in edges:
        for field in ("src", "dst"):
            key = edge[field]
            if key not in endpoints:
                raise ValueError(f"undeclared edge endpoint '{key}' (declare its node or member)")
            edge[field], port = endpoints[key]
            if port is not None:
                edge[field + "_port"] = port
        edge.setdefault("evidence", None)
    if layers:
        placed = [key for layer in layers for key in layer["nodes"]]
        flat = [node["id"] for node in nodes]
        if any(node["parent"] for node in nodes):
            raise ValueError("layers cannot be combined with node containers; use one or the other")
        if len(placed) != len(set(placed)) or set(placed) != set(flat):
            stray = sorted(set(flat) ^ set(placed)) or sorted({k for k in placed if placed.count(k) > 1})
            raise ValueError(f"every node belongs to exactly one layer: {', '.join(stray)}")
    return {"kind": kind, "title": title, "bindings": bindings, "layers": layers, "nodes": nodes, "edges": edges, "lanes": []}
