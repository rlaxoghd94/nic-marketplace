"""Language-neutral evidence from explicit module and file references."""

import posixpath as pp
import re

from messages import say

# Match declarations at statement boundaries. Never expand variables or run loaders.
DIRECTIVE = re.compile(
    r"""^\s*(?:(?:pub|public|export|global|static)\s+)*(?:"""
    r"""(?:#\s*include|@?include(?:_once)?|import|from|source|require(?:_once|_relative)?|load|using|use|open|alias|mod|with|\.)"""
    r"""(?:\s+|\s*[(<"']\s*)(?:(?:static|qualified|type)\s+)?"""
    r"""(?:[^;'"()]*?\s+from\s+)?[("'<> ]*(?P<ref>[\w@./\\:-]+))"""
)
PACKAGE = re.compile(r"(?m)^\s*(?:package|namespace)\s+([\w.\\]+)")
DYNAMIC = re.compile(r"""^\s*(?:import|require|source|include|load)\b\s*[( '"\t]*(?:[$#{]|.*[$]\{)""")
ROOTS = ("", "src", "lib", "include", "Sources", "app")


def scan(path, text, notes, entries):
    package = PACKAGE.search(text)
    refs = set()
    if text.startswith("#!") or pp.splitext(pp.basename(path))[0] in {"main", "index", "entrypoint"}:
        entries.add(path)
    for n, line in enumerate(text.splitlines(), 1):
        if DYNAMIC.match(line):
            notes.add(f"{path}:{n} · {say('dynamic_dependency')}")
        elif match := DIRECTIVE.match(line):
            ref = match["ref"].rstrip(".:")
            if ref:
                refs.add((n, ref))
    return refs, package[1] if package else ""


def names(path, package):
    stem = pp.splitext(path)[0]
    name = pp.basename(stem)
    result = {path, stem}
    if name in ("index", "mod", "__init__"):
        result.add(pp.dirname(path))
    if package:
        result.add(package.replace("\\", "/").replace(".", "/") + "/" + name)
    return result


def resolve(path, ref, spec, index, notes):
    """Try exact paths before namespace paths. Ambiguities stay visible."""
    raw = ref.replace("\\", "/").removeprefix("crate::").removeprefix("self::")
    folder, root = pp.dirname(path), spec["root"]
    candidates = [pp.normpath(pp.join(folder, raw)), pp.normpath(pp.join(root, raw)), raw]
    if not raw.startswith("."):
        parts = raw.replace("::", "/").replace(".", "/").strip("/").split("/")
        for i in range(len(parts), 0, -1):
            name = "/".join(parts[:i])
            candidates.extend(pp.normpath(pp.join(root, d, name)) for d in ROOTS)
            candidates.append(name)
    for key in dict.fromkeys(candidates):
        found = index.get(("path", key), set()) - {path}
        if len(found) == 1:
            return found
        if found:
            notes.add(f"{path} · {say('ambiguous_target', ref=ref)}")
            break
    return set()
