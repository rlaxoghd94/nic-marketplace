"""Static imports, bounded review units and nonrecursive SCC layering."""

import ast
from collections import defaultdict
import posixpath as pp
import re

import links as static_links
import messages
from messages import say
from storage import digest, source, require

BUDGET = 36_000  # ~12k tokens at 3 UTF-8 bytes/token. Do not discard tails.


def layers(edges):
    reverse = {v: set() for v in edges}
    for v, targets in edges.items():
        for w in targets:
            reverse[w].add(v)
    order, seen = [], set()
    for start in sorted(edges):
        stack = [(start, False)]
        while stack:
            v, done = stack.pop()
            if done:
                order.append(v)
            elif v not in seen:
                seen.add(v)
                stack.append((v, True))
                stack.extend((w, False) for w in sorted(edges[v]) if w not in seen)
    # In reverse finish order the importer components appear first.
    groups, owner = [], {}
    for start in reversed(order):
        if start in owner:
            continue
        members, stack = [], [start]
        while stack:
            v = stack.pop()
            if v not in owner:
                owner[v] = len(groups)
                members.append(v)
                stack.extend(reverse[v])
        groups.append(sorted(members))
    level = {}
    for i in reversed(range(len(groups))):
        level[i] = 1 + max((level[owner[w]] for v in groups[i] for w in edges[v] if owner[w] != i), default=-1)
    return {v: level[owner[v]] for v in edges}, [g for g in groups if len(g) > 1]


def split(path, lines, breaks):
    start = 0
    while start < len(lines):
        size = 0
        boundary = end = start
        while end < len(lines):
            if end in breaks:
                boundary = end
            cost = len(lines[end].encode()) + 1
            if size + cost > BUDGET and end > start:
                if boundary > start:
                    end = boundary
                break
            size += cost
            end += 1
        body = "\n".join(lines[start:end]).encode()
        yield {"path": path, "first": start + 1, "last": end, "hash": digest(body), "bytes": len(body)}
        start = end
    if not lines:
        yield {"path": path, "first": 1, "last": 0, "hash": digest(b""), "bytes": 0}


def parse(path, info, text, notes, entries):
    kind = info["kind"]
    breaks, refs, package = set(), set(), ""
    if kind == "config":
        return breaks, refs, package
    if kind == "py":
        try:
            tree = ast.parse(text)
        except SyntaxError as exc:
            notes.add(f"{path}:{exc.lineno} · {say('python_syntax')}")
            return breaks, refs, package
        breaks = {n.lineno - 1 for n in tree.body if hasattr(n, "lineno")}
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                refs.update((node.lineno, alias.name) for alias in node.names)
            elif isinstance(node, ast.ImportFrom):
                prefix = "." * node.level + (node.module or "")
                if node.module:
                    refs.add((node.lineno, prefix))
                for name in node.names:
                    if name.name != "*":
                        refs.add((node.lineno, prefix + ("." if node.module else "") + name.name))
            elif isinstance(node, ast.Call) and (
                getattr(node.func, "attr", "") == "import_module" or getattr(node.func, "id", "") == "__import__"
            ):
                if node.args and isinstance(node.args[0], ast.Constant) and isinstance(node.args[0].value, str):
                    refs.add((node.lineno, node.args[0].value))
                else:
                    notes.add(f"{path}:{node.lineno} · {say('dynamic_import')}")
        if pp.basename(path) == "__main__.py" or re.search(r'__name__\s*==\s*["\x27]__main__', text):
            entries.add(path)
        return breaks, refs, package

    def strip_comment(match):
        return "\n" * match[0].count("\n") if match[0].startswith("/") else match[0]

    clean = re.sub(
        r"""(?s)"(?:\\.|[^"\\])*"|'(?:\\.|[^'\\])*'|\x60[^\x60]*\x60|//[^\n]*|/\*.*?\*/""", strip_comment, text
    )
    breaks = {
        i
        for i, line in enumerate(clean.splitlines())
        if re.match(
            r"(?:export |public |private |internal |async )*(?:func|function|class|interface|type|fun|object|const|var)\b",
            line,
        )
    }
    if kind == "generic":
        refs, package = static_links.scan(path, clean, notes, entries)
    elif kind == "go":
        for group in re.finditer(r"(?ms)^\s*import\s+(\([^)]*\)|[^\n]+)", clean):
            for match in re.finditer(r'["\x60]([^"\x60]+)["\x60]', group[1]):
                refs.add((clean.count("\n", 0, group.start(1) + match.start()) + 1, match[1]))
        if re.search(r"(?m)^func\s+main\s*\(", clean):
            entries.add(path)
    elif kind == "js":
        pattern = (
            r"""(?:\b(?:import|export)\s+(?:[^;"'\x60]*?\bfrom\s*)?|\b(?:require|import)\s*\(\s*)["']([^"'\n]+)["']"""
        )
        for match in re.finditer(pattern, clean):
            refs.add((clean.count("\n", 0, match.start(1)) + 1, match[1]))
        if re.search(r"""\b(?:import|require)\s*\((?!\s*["'])""", clean):
            notes.add(f"{path} · {say('dynamic_module')}")
        if re.search(r"^(?:index|main|server|app)\.", pp.basename(path), re.IGNORECASE):
            entries.add(path)
    elif kind == "jvm":
        pkg = re.search(r"(?m)^\s*package\s+([\w.]+)", clean)
        package = pkg[1] if pkg else ""
        for match in re.finditer(r"(?m)^\s*import\s+(?:static\s+)?([\w.*]+)", clean):
            refs.add((clean.count("\n", 0, match.start(1)) + 1, match[1]))
        if re.search(r"\b(?:fun|void)\s+main\s*\(", clean):
            entries.add(path)
        if re.search(r"@(Inject|Autowired|Bean|Component)\b|Class\.forName", clean):
            notes.add(f"{path} · {say('runtime_injection')}")
    return breaks, refs, package


def norm(*parts):
    return pp.normpath(pp.join(*parts))


def aliases(path, spec, package):
    folder, stem = pp.dirname(path), pp.splitext(path)[0]
    names = {stem, path}
    if spec["kind"] == "go":
        names = {norm(spec.get("name", ""), pp.relpath(folder or ".", spec["root"]))}
    elif spec["kind"] == "py":
        if pp.basename(stem) == "__init__":
            names.add(folder)
        for base in [".", "src", *spec["roots"]]:
            prefix = norm(spec["root"], base)
            for alias in list(names):
                if prefix != "." and alias.startswith(prefix + "/"):
                    names.add(alias[len(prefix) + 1 :])
    elif spec["kind"] == "js":
        if pp.basename(stem) == "index":
            names.add(folder)
        name = spec.get("name")
        if name:
            rel = pp.relpath(stem, spec["root"])
            names.update({norm(name, rel), norm(name, rel.removeprefix("src/"))})
            if rel in ("index", "src/index") or pp.relpath(path, spec["root"]) in [
                norm(entry) for entry in spec["entries"]
            ]:
                names.add(name)
    elif spec["kind"] == "jvm":
        names = {package, package + "." + pp.basename(stem)}
    return names


def targets(path, ref, spec, index):
    kind = spec["kind"]
    folder = pp.dirname(path)
    candidates = [ref]
    if kind == "py":
        depth = len(ref) - len(ref.lstrip("."))
        name = ref[depth:].replace(".", "/")
        candidates = (
            [norm(folder, *[".."] * (depth - 1), name)]
            if depth
            else [norm(spec["root"], "src", name), norm(spec["root"], name), name]
        )
    elif kind == "js":
        ref = ref.split("?")[0]
        if ref.startswith("."):
            candidates = [norm(folder, ref)]
            if ref.endswith((".js", ".mjs", ".cjs")):
                candidates.append(pp.splitext(candidates[0])[0])
        else:
            base = norm(spec["root"], spec.get("base", ""))
            for key, patterns in spec.get("aliases", {}).items():
                match = re.fullmatch(re.escape(key).replace(r"\*", "(.*)"), ref)
                if match:
                    candidates = [norm(base, pat.replace("*", match[1] if match.groups() else "")) for pat in patterns]
                    break
            candidates.append(norm(base, ref))
    elif kind == "jvm":
        parts = ref.removesuffix(".*").split(".")
        candidates = [".".join(parts[:i]) for i in range(len(parts), 0, -1)]
    for candidate in candidates:
        if index.get((kind, candidate)):
            return index[kind, candidate]
    return set()


def analyze(path, info):
    raw = source(path)
    require(digest(raw) == info["hash"], say("changed_while_mapping", path=path))
    text = raw.decode("utf-8-sig", errors="replace")
    notes, entries = set(), set()
    if "\ufffd" in text:
        notes.add(f"{path} · {say('not_utf8')}")
    breaks, refs, package = parse(path, info, text, notes, entries)
    return {
        "hash": info["hash"],
        "kind": info["kind"],
        "language": messages.LANGUAGE,  # of the notes
        "notes": sorted(notes),
        "entries": sorted(entries),
        "refs": sorted(refs),
        "package": package,
        "parts": list(split(path, text.splitlines(), breaks)),
    }


def build(mapping, cache=None):
    notes, entries = set(mapping["notes"]), set(mapping["entries"])
    packs, owners, index = defaultdict(list), defaultdict(set), defaultdict(set)
    specs, imports, bundles = {}, {}, {}
    facts = {}
    for path, info in sorted(mapping["files"].items()):
        kind = info["kind"]
        fact = (cache or {}).get(path, {})
        if (fact.get("hash"), fact.get("kind"), fact.get("language")) != (info["hash"], kind, messages.LANGUAGE):
            fact = analyze(path, info)
        facts[path] = fact
        notes.update(fact["notes"])
        entries.update(fact["entries"])
        imports[path], package = fact["refs"], fact["package"]
        area = "@config" if kind == "config" else (pp.dirname(path) or ".")
        if kind != "config":
            settings = mapping["projects"].get(info["root"], {}).get(kind, {})
            spec = specs[path] = {"roots": [], "entries": [], **settings, **info}
            for name in static_links.names(path, package):
                index["path", name].add(path)
            for name in aliases(path, spec, package):
                index[kind, name].add(path)
        group = packs[area]
        for section in fact["parts"]:
            if section["bytes"] > BUDGET:
                notes.add(f"{path}:{section['first']} · {say('long_line')}")
            if not group or bundles[group[-1]]["bytes"] + section["bytes"] > BUDGET:
                key = "b" + digest([area, len(group)])[:12]
                bundles[key] = {"area": area, "parts": [], "bytes": 0}
                group.append(key)
            bundles[group[-1]]["parts"].append(section)
            bundles[group[-1]]["bytes"] += section["bytes"]
            owners[path].add(group[-1])
    explicit = mapping.get("inventory", {}).get("metadata", {}).get("edges", {})
    generic = sorted(p for p, info in mapping["files"].items() if info["kind"] == "generic")
    if generic:
        notes.add(
            say("generic_analysis", count=len(generic))
        )
    for key, bundle in bundles.items():
        links = defaultdict(set)
        bundle["fingerprint"] = digest(bundle["parts"])
        for section in bundle["parts"]:
            path = section["path"]
            for target in explicit.get(path, []):
                for dep in owners[target] - {key}:
                    links[dep].add(f"{path} → {target} (project.json)")
            for line, ref in sorted(imports[path]):
                spec = specs[path]
                found = targets(path, ref, spec, index) if spec["kind"] != "generic" else set()
                if not found and (spec["kind"] == "generic" or ref.startswith(("./", "../"))):
                    found = static_links.resolve(path, ref, spec, index, notes)
                if not found and spec["kind"] == "generic":
                    notes.add(f"{path}:{line} · {say('unknown_reference', ref=ref)}")
                elif not found and (
                    ref.startswith("@/")
                    or (ref.startswith(".") and spec["kind"] in ("js", "generic"))
                    or (specs[path]["kind"] == "go" and ref.startswith(specs[path].get("name", "\0") + "/"))
                ):
                    notes.add(f"{path}:{line} · {say('unresolved_import', ref=ref)}")
                for target in found:
                    for dep in owners[target] - {key}:
                        links[dep].add(f"{path}:{line} → {ref}")
            # Only split files and languages with package-level implicit names
            # need conservative peer edges. Separate JS/Python files use imports.
            if bundle["area"] != "@config":
                peers = packs[bundle["area"]] if specs[path]["kind"] in ("go", "jvm") else owners[path]
                for sibling in peers:
                    if sibling != key:
                        links[sibling].add("split bundle of the same area")
        bundle["deps"] = {k: sorted(v) for k, v in sorted(links.items())}
    depths, cycles = layers({k: b["deps"] for k, b in bundles.items()})
    for key, depth in depths.items():
        bundles[key]["layer"] = depth
    mapping.update(notes=sorted(notes), entries=sorted(entries))
    return {"facts": facts, "bundles": bundles, "cycles": cycles, "layers": max(depths.values()) + 1}
