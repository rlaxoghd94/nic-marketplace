"""Check declared bindings across detail sheets, and statically inspect cited Python code."""

import ast
import re
import sys
import tokenize
from collections import defaultdict
from functools import lru_cache

FUNCTIONS = (ast.FunctionDef, ast.AsyncFunctionDef)


def visible_names(label):
    return set(re.findall(r"[^\W\d]\w*", label))


def statements(node):
    """Walk one callable without collecting returns and assignments from nested scopes."""
    for child in ast.iter_child_nodes(node):
        if not isinstance(child, (*FUNCTIONS, ast.ClassDef, ast.Lambda)):
            yield child
            yield from statements(child)


def factory_choices(fn, types):
    body = list(statements(fn))
    if not any(isinstance(n, (ast.If, ast.IfExp, ast.Match)) for n in body):
        return set()
    assigned = defaultdict(set)
    invoked = set()
    returned = set()
    for n in body:
        if isinstance(n, ast.Assign) and isinstance(n.value, ast.Name):
            for target in n.targets:
                if isinstance(target, ast.Name) and n.value.id in types:
                    assigned[target.id].add(types[n.value.id])
        if isinstance(n, ast.Call) and isinstance(n.func, ast.Name):
            invoked.add(n.func.id)
        if isinstance(n, (ast.Return, ast.Yield)):
            values = (
                (n.value.body, n.value.orelse)
                if isinstance(n.value, ast.IfExp)
                else (n.value,)
            )
            for value in values:
                if (
                    isinstance(value, ast.Call)
                    and isinstance(value.func, ast.Name)
                    and value.func.id in types
                ):
                    returned.add(types[value.func.id])
    choices = returned if len(returned) > 1 else set()
    for name in invoked:
        if len(assigned[name]) > 1:
            choices.update(assigned[name])
    return choices


def check_bindings(app, models, needs_class):
    declared = {pair for model in models for pair in model["bindings"]}
    if not declared:
        return
    components = set()
    parents = defaultdict(set)
    for model in models:
        refs = {n["id"]: n["evidence"] for n in model["nodes"]}
        if model["kind"] == "component":
            components.update(refs.values())
        else:
            for edge in model["edges"]:
                if edge["label"] in {"implements", "extends"}:
                    parents[refs[edge["src"]]].add(refs[edge["dst"]])
    for contract, concrete in sorted(declared):
        if concrete not in components:
            raise ValueError(f"{app}/component: 구현체 노드의 근거 누락: {concrete}")
        if needs_class:
            seen, pending = set(), list(parents[concrete])
            while pending:
                base = pending.pop()
                if base not in seen:
                    seen.add(base)
                    pending.extend(parents[base])
            if contract not in seen:
                raise ValueError(
                    f"{app}/class: 구현체에서 계약까지의 상속·구현 관계 누락: {concrete} → {contract}"
                )


def verify_detail(repo, sheets, class_apps):
    @lru_cache(maxsize=None)
    def declarations(path):
        with tokenize.open(repo / path) as source:
            try:
                tree = ast.parse(source.read(), filename=path)
            except SyntaxError:
                print(
                    f"Python 구문 분석 불가: {path}. 구현체와 시그니처를 코드로 대조하세요.",
                    file=sys.stderr,
                )
                return {}, {}
        symbols, types = {}, {}
        for item in tree.body:
            if isinstance(item, ast.ImportFrom):
                for alias in item.names:
                    if alias.name[:1].isupper():
                        types[alias.asname or alias.name] = alias.name
            if isinstance(item, ast.ClassDef):
                types[item.name] = item.name
                symbols[item.name] = item
                for method in item.body:
                    if isinstance(method, FUNCTIONS):
                        symbols[f"{item.name}.{method.name}"] = method
            elif isinstance(item, FUNCTIONS):
                symbols[item.name] = item
        return symbols, types

    for app, models in sheets.items():
        check_bindings(app, models, app in class_apps)
        component_names, class_names = set(), set()
        class_bases, class_links = {}, set()
        factory_refs = set()
        for model in models:
            for node in model["nodes"]:
                if model["kind"] == "component":
                    component_names.update(visible_names(node["label"]))
                    factory_refs.add(node["evidence"])
                else:
                    class_names.update(visible_names(node["label"]))
                    path, _, name = node["evidence"].partition("#")
                    if not path.endswith(".py"):
                        continue
                    symbols, types = declarations(path)
                    owner = symbols.get(name)
                    if not isinstance(owner, ast.ClassDef):
                        continue
                    class_bases[name] = {
                        types.get(base.id, base.id)
                        for base in owner.bases
                        if isinstance(base, ast.Name)
                    }
                    for row in node["rows"]:
                        if not row["id"].endswith("()"):
                            continue
                        method = symbols.get(f"{name}.{row['id'][:-2]}")
                        if method is None:
                            continue
                        args = method.args
                        parameters = [*args.posonlyargs, *args.args, *args.kwonlyargs]
                        parameters.extend(a for a in (args.vararg, args.kwarg) if a)
                        # Legacy rows containing just a return type describe zero inputs.
                        signature = row["label"].removeprefix("async ").strip()
                        inputs = (
                            signature.rpartition(")")[0]
                            if signature.startswith("(")
                            else ""
                        )
                        missing = [
                            a.arg
                            for a in parameters
                            if a.arg not in {"self", "cls"}
                            and a.arg not in visible_names(inputs)
                        ]
                        if missing:
                            raise ValueError(
                                f"{app}/class: {path}#{name}.{method.name} 인자 누락: {', '.join(missing)}"
                            )
            if model["kind"] == "class":
                labels = {n["id"]: visible_names(n["label"]) for n in model["nodes"]}
                for edge in model["edges"]:
                    if edge["label"] in {"extends", "implements"}:
                        class_links.update(
                            (child, parent)
                            for child in labels[edge["src"]]
                            for parent in labels[edge["dst"]]
                        )
            if model["kind"] == "component":
                factory_refs.update(e["evidence"] for e in model["edges"])

        for ref in sorted(factory_refs):
            path, _, name = ref.partition("#")
            if not path.endswith(".py") or not name:
                continue
            symbols, types = declarations(path)
            symbol = symbols.get(name)
            if symbol is None and "." not in name:
                matches = [s for key, s in symbols.items() if key.endswith("." + name)]
                symbol = matches[0] if len(matches) == 1 else None
            if isinstance(symbol, ast.ClassDef) and not symbol.name.endswith("Factory"):
                continue
            methods = symbol.body if isinstance(symbol, ast.ClassDef) else [symbol]
            for fn in methods:
                if not isinstance(fn, FUNCTIONS) or fn.name.split("_")[0] not in {
                    "create",
                    "build",
                    "provide",
                    "get",
                    "make",
                }:
                    continue
                choices = factory_choices(fn, types)
                missing = choices - component_names
                if missing:
                    raise ValueError(
                        f"{app}/component: {path}#{fn.name} 구현체 누락: {', '.join(sorted(missing))}"
                    )
                # If the class sheets cover the factory's declared contract, show its concrete types too.
                returns = (
                    visible_names(ast.unparse(fn.returns)) if fn.returns else set()
                )
                if returns & class_names and choices - class_names:
                    raise ValueError(
                        f"{app}/class: {path}#{fn.name} 구현체 누락: {', '.join(sorted(choices - class_names))}"
                    )
                for concrete in sorted(choices):
                    for contract in sorted(
                        class_bases.get(concrete, set()) & returns & class_names
                    ):
                        if (concrete, contract) not in class_links:
                            raise ValueError(
                                f"{app}/class: {concrete} → {contract} 상속·구현 관계 누락"
                            )
