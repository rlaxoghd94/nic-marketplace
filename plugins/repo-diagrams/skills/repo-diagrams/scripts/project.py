"""Validate the agent's manifest-backed inventory and the fixed diagram catalogue."""

import fnmatch
import re
from pathlib import Path

import yaml

from validate import UniqueKeyLoader, evidence_file

SETS = {
    "app": (
        "route-map",
        "component-tree",
        "state-flow",
        "component",
        "sequence",
        "state-machine",
        "deployment",
    ),
    "webapi": ("class", "component", "erd", "sequence", "data-flow", "deployment"),
    "worker": (
        "class",
        "component",
        "erd",
        "sequence",
        "data-flow",
        "state-machine",
        "timing",
        "deployment",
    ),
}
MANIFESTS = (
    "settings.gradle",
    "settings.gradle.kts",
    "build.gradle",
    "build.gradle.kts",
    "libs.versions.toml",
    "package.json",
    "pnpm-workspace.yaml",
    "go.work",
    "go.mod",
    "Cargo.toml",
    "pyproject.toml",
    "pom.xml",
    "*.sln",
    "*.slnx",
    "*.csproj",
    "*.fsproj",
    "MODULE.bazel",
    "WORKSPACE",
    "WORKSPACE.bazel",
    "BUILD",
    "BUILD.bazel",
    "CMakeLists.txt",
    "Package.swift",
    "pubspec.yaml",
    "composer.json",
    "Gemfile",
    "*.gemspec",
    "mix.exs",
    "dune",
    "dune-project",
    "requirements*.txt",
    "setup.py",
    "setup.cfg",
)
SLUG = re.compile(r"[a-z0-9]+(?:-[a-z0-9]+)*")


def check_id(value):
    if not isinstance(value, str) or not SLUG.fullmatch(value):
        raise ValueError(f"안전한 kebab-case ID가 필요합니다: {value!r}")
    return value


def manifest(repo, value):
    path = evidence_file(repo, value)
    if not any(fnmatch.fnmatchcase(path.name, name) for name in MANIFESTS):
        raise ValueError(
            f"모듈 선언·의존 관계에는 빌드 매니페스트 근거가 필요합니다: {value}"
        )
    return path


def load_project(repo, stage):
    data = yaml.load((stage / "project.yml").read_text(), Loader=UniqueKeyLoader)
    if (
        not isinstance(data, dict)
        or not isinstance(data.get("modules"), list)
        or not data["modules"]
    ):
        raise ValueError("project.yml에 modules 목록이 필요합니다.")
    if not isinstance(data.get("dependencies"), list) or not isinstance(
        data.get("external", []), list
    ):
        raise ValueError("dependencies 및 external은 목록이어야 합니다.")
    modules = {}
    for item in data["modules"]:
        mid = check_id(item["id"])
        if mid in modules:
            raise ValueError(f"중복된 모듈 ID: {mid}")
        folder = Path(item["path"])
        if (
            folder.is_absolute()
            or ".." in folder.parts
            or not (repo / folder).resolve().is_relative_to(repo)
            or not (repo / folder).is_dir()
        ):
            raise ValueError(f"{mid}: 모듈 경로를 확인하세요.")
        manifest(repo, item["manifest"])
        if not isinstance(item.get("reason"), str) or not item["reason"].strip():
            raise ValueError(f"{mid}: 앱/공통 및 주 유형 판단 이유가 필요합니다.")
        evidence = item.get("evidence")
        if not isinstance(evidence, list) or not evidence:
            raise ValueError(f"{mid}: 판단 근거 파일이 필요합니다.")
        for ref in evidence:
            evidence_file(repo, ref)
        if item["role"] == "app":
            if not isinstance(item.get("type"), str) or item["type"] not in SETS:
                raise ValueError(f"{mid}: 주 유형 하나를 결정한 뒤 진행하세요.")
        elif item["role"] != "common" or "type" in item:
            raise ValueError(f"{mid}: 공통모듈에는 앱 유형을 지정할 수 없습니다.")
        modules[mid] = item
    external = set()
    for system in data.get("external", []):
        sid = check_id(system["id"])
        if sid in modules or sid in external:
            raise ValueError(f"중복 ID: {sid}")
        evidence_file(repo, system["evidence"])
        external.add(sid)
    seen = set()
    for dep in data["dependencies"]:
        pair = dep["from"], dep["to"]
        if (
            pair[0] not in modules
            or pair[1] not in modules.keys() | external
            or pair in seen
        ):
            raise ValueError(f"등록되지 않았거나 중복된 의존 관계: {pair}")
        (evidence_file if pair[1] in external else manifest)(repo, dep["evidence"])
        seen.add(pair)
    return data


def describe(project):
    return "\n".join(
        f"{m['id']} [{m.get('type', '공통모듈')}] {m['reason']} "
        f"({', '.join(m['evidence'])})"
        for m in project["modules"]
    )
