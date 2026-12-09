"""Compare the inventory with mechanically extracted dependency facts and report coverage."""

import fnmatch
import re
from collections import Counter
from pathlib import Path

import yaml

from preflight import git
from project import MANIFESTS
from validate import UniqueKeyLoader

METHODS = {
    "builtin": "내장 명령",
    "tool": "외부 도구",
    "script": "추출 스크립트",
    "manual": "수동",
}


def _text(value, where):
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"facts.yml {where}: 비어 있지 않은 문자열이 필요합니다.")
    return value.strip()


def load_facts(stage, project):
    """Return {(from, to): (method, omit reason or None)} and the extraction records."""
    path = stage / "facts.yml"
    if not path.is_file():
        return None, {}
    data = yaml.load(path.read_text(encoding="utf-8"), Loader=UniqueKeyLoader)
    if (
        not isinstance(data, dict)
        or set(data) - {"extraction", "edges"}
        or not isinstance(data.get("extraction"), list)
        or not data["extraction"]
        or not isinstance(data.get("edges", []), list)
    ):
        raise ValueError("facts.yml에는 extraction 목록과 edges 목록만 둡니다.")
    modules = {m["id"] for m in project["modules"]}
    targets = modules | {e["id"] for e in project.get("external", [])}
    runs = {}
    for item in data["extraction"]:
        if not isinstance(item, dict) or set(item) - {
            "id",
            "method",
            "command",
            "covers",
            "note",
        }:
            raise ValueError("facts.yml extraction 항목의 키를 확인하세요.")
        rid = _text(item.get("id"), "extraction.id")
        if rid in runs:
            raise ValueError(f"facts.yml: 중복된 추출 ID: {rid}")
        if item.get("method") not in METHODS:
            raise ValueError(
                f"facts.yml {rid}: method는 {', '.join(METHODS)} 중 하나입니다."
            )
        if item["method"] != "manual":
            _text(item.get("command"), f"{rid}.command")
        covers = item.get("covers")
        if not isinstance(covers, list) or not covers or set(covers) - modules:
            raise ValueError(
                f"facts.yml {rid}: covers에 project.yml의 모듈 ID를 하나 이상 적으세요."
            )
        runs[rid] = item
    edges = {}
    for edge in data.get("edges", []):
        if not isinstance(edge, dict) or set(edge) - {"from", "to", "by", "omit"}:
            raise ValueError("facts.yml edges 항목의 키를 확인하세요.")
        pair = edge.get("from"), edge.get("to")
        run = runs.get(edge.get("by"))
        if pair[0] not in modules or pair[1] not in targets or pair[0] == pair[1]:
            raise ValueError(f"facts.yml: 등록되지 않은 의존 관계: {pair}")
        if run is None or pair[0] not in run["covers"]:
            raise ValueError(
                f"facts.yml {pair}: by는 {pair[0]}를 covers에 둔 추출 ID여야 합니다."
            )
        if pair in edges:
            raise ValueError(f"facts.yml: 중복된 의존 관계: {pair}")
        omit = edge.get("omit")
        edges[pair] = (
            run["method"],
            None if omit is None else _text(omit, f"{pair}.omit"),
        )
    return edges, runs


def owners(repo, project):
    """Map every tracked file to the module with the longest matching path."""
    roots = sorted(
        ((Path(m["path"]).parts, m["id"]) for m in project["modules"]),
        key=lambda item: -len(item[0]),
    )
    result = {}
    for name in git(repo, "ls-files").splitlines():
        parts = Path(name).parts
        result[name] = next(
            (mid for root, mid in roots if parts[: len(root)] == root), None
        )
    return result


def name_hits(repo, project, owned):
    """Yield (from, to, manifest, name) where a manifest mentions another module's name."""
    names = {}
    for module in project["modules"]:
        extra = module.get("names", [])
        if not isinstance(extra, list) or not all(isinstance(n, str) for n in extra):
            raise ValueError(f"{module['id']}: names는 문자열 목록이어야 합니다.")
        found = {module["id"], Path(module["path"]).name, *extra}
        names[module["id"]] = sorted(n for n in found if len(n) >= 3)
    for name, owner in sorted(owned.items()):
        if owner is None or not any(
            fnmatch.fnmatchcase(Path(name).name, m) for m in MANIFESTS
        ):
            continue
        try:
            text = (repo / name).read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            continue
        for other, candidates in names.items():
            if other == owner:
                continue
            for candidate in candidates:
                if re.search(rf"(?<![\w-]){re.escape(candidate)}(?![\w-])", text):
                    yield owner, other, name, candidate
                    break


def check_facts(repo, stage, project):
    """Fail on extracted edges missing from the inventory; return report lines."""
    edges, runs = load_facts(stage, project)
    deps = {(d["from"], d["to"]) for d in project["dependencies"]}
    lines = []
    origin = Counter()
    if edges is None:
        lines.append(
            "경고: facts.yml이 없습니다. 모든 의존 관계를 수동 확인으로 집계합니다."
        )
        edges = {}
    missing = sorted(p for p, (_, omit) in edges.items() if not omit and p not in deps)
    if missing:
        raise ValueError(
            "추출된 의존 관계가 project.yml에 없습니다. dependencies에 넣거나 "
            "facts.yml의 해당 간선에 omit 사유를 적으세요: "
            + ", ".join(f"{a} → {b}" for a, b in missing)
        )
    both = sorted(p for p, (_, omit) in edges.items() if omit and p in deps)
    if both:
        raise ValueError(
            "omit으로 생략한 의존 관계가 project.yml에 있습니다: "
            + ", ".join(f"{a} → {b}" for a, b in both)
        )
    for pair in deps:
        origin[edges[pair][0] if pair in edges else "manual"] += 1
    owned = owners(repo, project)
    known = deps | set(edges)
    seen = set()
    for src, dst, manifest, name in name_hits(repo, project, owned):
        if (src, dst) in known or (src, dst) in seen:
            continue
        seen.add((src, dst))
        lines.append(
            f"경고: {manifest}에 {dst}의 이름 '{name}'이 있지만 {src} → {dst} "
            "의존 관계가 없습니다. 선언을 확인하세요."
        )
    covered = {m for run in runs.values() if run["method"] != "manual" for m in run["covers"]}
    uncovered = sorted(m["id"] for m in project["modules"] if m["id"] not in covered)
    if runs and uncovered:
        lines.append("기계 추출 범위 밖의 모듈: " + ", ".join(uncovered))
    total = len(owned)
    inside = sum(1 for owner in owned.values() if owner)
    outside = Counter(
        Path(name).parts[0] for name, owner in owned.items() if owner is None
    )
    lines.append(
        f"파일 범위: 추적 파일 {total}개 중 {inside}개가 모듈에 속합니다"
        + (f" ({inside * 100 // total}%)." if total else ".")
    )
    if outside:
        lines.append(
            "모듈 밖 상위 경로: "
            + ", ".join(f"{name} {count}개" for name, count in outside.most_common(5))
        )
    lines.append(
        "의존 관계 출처: "
        + (
            ", ".join(
                f"{label} {origin[key]}개" for key, label in METHODS.items() if origin[key]
            )
            or "없음"
        )
    )
    return lines
