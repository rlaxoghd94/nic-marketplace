"""Validate source structure and evidence before any output is laid out or written."""

from pathlib import Path, PureWindowsPath
import re

import yaml

from d2_subset import DIRECTIONS, ID, parse_d2

TITLES = {
    "module-dependency": "모듈 의존 관계",
    "route-map": "라우트와 페이지",
    "component-tree": "페이지 컴포넌트",
    "state-flow": "상태와 데이터 흐름",
    "component": "레이어 구조",
    "sequence": "호출 순서",
    "state-machine": "상태 전이",
    "deployment": "배포 구조",
    "class": "도메인 모델과 인터페이스",
    "erd": "데이터베이스 스키마",
    "data-flow": "데이터 흐름",
    "timing": "처리 시간과 주기",
}

KINDS = (*DIRECTIONS, "sequence", "timing")


class UniqueKeyLoader(yaml.SafeLoader):
    def construct_mapping(self, node, deep=False):
        keys = [self.construct_object(key) for key, _ in node.value]
        if any(not isinstance(key, str) for key in keys):
            raise ValueError("YAML keys must be strings")
        if len(keys) != len(set(keys)):
            raise ValueError("duplicate YAML key")
        return super().construct_mapping(node, deep)


def _fields(obj, required, optional, where):
    if not isinstance(obj, dict):
        raise ValueError(f"{where}: expected a mapping")
    missing = required - obj.keys()
    extra = obj.keys() - (required | optional)
    if missing or extra:
        raise ValueError(f"{where}: missing keys {sorted(missing)}, unsupported keys {sorted(extra)}")


def _items(value, where):
    if not isinstance(value, list) or not value:
        raise ValueError(f"{where}: expected a nonempty list")
    return value


def _identity(item, ids, where):
    key = item["id"]
    if not isinstance(key, str) or not re.fullmatch(ID, key) or key in ids:
        raise ValueError(f"{where}: invalid or duplicate id '{key}'")
    label = item["label"]
    if not isinstance(label, str) or not label.strip() or any(ord(c) < 32 for c in label):
        raise ValueError(f"{where}.{key}: expected a nonempty, single-line label")
    ids.add(key)


def _ms(value, where):
    if type(value) is not int or value < 0:
        raise ValueError(f"{where}: time must be a nonnegative integer in milliseconds")
    return value


def _timing(source):
    try:
        if any(isinstance(token, (yaml.tokens.AliasToken, yaml.tokens.AnchorToken, yaml.tokens.TagToken))
               for token in yaml.scan(source)):
            raise ValueError("timing YAML aliases, anchors and explicit tags are unsupported")
        doc = yaml.load(source, Loader=UniqueKeyLoader)
    except (yaml.YAMLError, RecursionError) as err:
        raise ValueError(f"invalid timing YAML: {err}") from err
    _fields(doc, {"lanes"}, set(), "timing")
    common = {"id", "label", "evidence"}
    lane_ids = set()
    for lane in _items(doc["lanes"], "lanes"):
        _fields(lane, common | {"events"}, {"relative"}, "lane")
        _identity(lane, lane_ids, "lane")
        relative = lane.get("relative", False)
        if type(relative) is not bool:
            raise ValueError(f"{lane['id']}: relative must be a boolean")
        event_ids = set()
        elapsed = 0
        for event in _items(lane["events"], f"{lane['id']}.events"):
            times = {"duration_ms"} if relative else {"start_ms", "end_ms"}
            _fields(event, common | times, set(), f"{lane['id']}.event")
            _identity(event, event_ids, f"{lane['id']}.event")
            key = f"{lane['id']}.{event['id']}"
            if relative:
                duration = _ms(event.pop("duration_ms"), key)
                event["start_ms"] = elapsed
                elapsed += duration
                event["end_ms"] = elapsed
            else:
                start = _ms(event["start_ms"], key)
                end = _ms(event["end_ms"], key)
                if end < start:
                    raise ValueError(f"{key}: end_ms precedes start_ms")
    return {"kind": "timing", "nodes": [], "edges": [], "lanes": doc["lanes"]}


def evidence_file(repo, value):
    if not isinstance(value, str) or not value.strip():
        raise ValueError("missing evidence (use a repo-relative file or file#symbol)")
    path, marker, symbol = value.partition("#")
    relative = Path(path)
    if (not path or path != path.strip() or relative.is_absolute() or PureWindowsPath(path).drive
            or ".." in relative.parts or "\\" in path or any(ord(c) < 32 for c in value)
            or (marker and not symbol.strip())):
        raise ValueError(f"invalid repo-relative evidence '{value}'")
    target = (repo / relative).resolve()
    if not target.is_relative_to(repo) or not target.is_file():
        raise ValueError(f"evidence file missing or outside repo: '{path}'")
    return relative


def _evidence(item, where, repo):
    try:
        evidence_file(repo, item.get("evidence"))
    except ValueError as err:
        raise ValueError(f"{where}: {err}") from err


def load_diagram(source: Path, kind: str, repo: Path) -> dict:
    if kind not in KINDS:
        raise ValueError(f"unknown diagram kind '{kind}'")
    try:
        repo = Path(repo).resolve()
        if not repo.is_dir():
            raise ValueError(f"repository directory does not exist: {repo}")
        data = Path(source).read_text(encoding="utf-8")
        model = _timing(data) if kind == "timing" else parse_d2(data, kind)
        for contract, concrete in model.get("bindings", ()):
            evidence_file(repo, contract)
            evidence_file(repo, concrete)
        for node in model["nodes"]:
            _evidence(node, node["id"], repo)
            for row in node["rows"]:
                _evidence(row, f"{node['id']}.{row['id']}", repo)
        for edge in model["edges"]:
            _evidence(edge, f"{edge['src']} -> {edge['dst']}", repo)
        for lane in model["lanes"]:
            _evidence(lane, lane["id"], repo)
            for event in lane["events"]:
                _evidence(event, f"{lane['id']}.{event['id']}", repo)
    except (OSError, RuntimeError) as err:
        raise ValueError(f"cannot validate source or evidence: {err}") from err

    node_limit = 8 if kind == "sequence" else 15
    node_count = len(model["nodes"]) + sum(1 + len(lane["events"]) for lane in model["lanes"])
    if node_count > node_limit or len(model["edges"]) > 25:
        unit = "participants / 25 messages" if kind == "sequence" else "nodes / 25 edges"
        raise ValueError(f"{kind} exceeds the limit of {node_limit} {unit}; split the diagram")
    return model
