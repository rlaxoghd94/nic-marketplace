"""Classify, render for visual review, then publish the reviewed bytes."""

import argparse
import hashlib
import html
import json
import os
import re
import shutil
import sys
import tempfile
from pathlib import Path
from string import Template

import yaml

from detail import verify_detail
from facts import check_facts
from preflight import git
from project import SETS, check_id, describe, load_project
from validate import TITLES, load_diagram

CATALOG = tuple(dict.fromkeys(kind for kinds in SETS.values() for kind in kinds))
REPORT_TAG = '<script type="application/json" id="repo-diagrams-files">'
OMISSION = re.compile(r"^생략 사유:\s*(\S.*)$", re.MULTILINE)


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def files(folder):
    result = {}
    for file in sorted(folder.rglob("*")):
        if file.is_symlink():
            raise ValueError(f"작업 디렉터리의 심볼릭 링크를 확인하세요: {file}")
        if file.is_file():
            result[file.relative_to(folder).as_posix()] = file
    return result


def inputs(stage):
    found = {}
    for entry in sorted(stage.iterdir()):
        if entry.name in {".run.json", ".preview", ".review.json"}:
            continue
        if entry.is_symlink():
            raise ValueError(f"작업 입력의 심볼릭 링크: {entry}")
        if entry.is_file():
            found[entry.name] = entry
        else:
            found.update({f"{entry.name}/{p}": f for p, f in files(entry).items()})
    return found


def link(path, label):
    return f'<a href="{html.escape(str(path), quote=True)}">{html.escape(label)}</a>'


def page(title, *, context, intro, nav_title, items, body, resource="", inventory="", byline=""):
    template = Path(__file__).resolve().parent.parent / "assets/index.html"
    theme = yaml.safe_load(template.with_name("theme.yaml").read_text(encoding="utf-8"))
    return Template(template.read_text(encoding="utf-8")).substitute(
        title=html.escape(title),
        byline=f' <small lang="en">{html.escape(byline)}</small>' if byline else "",
        packing=template.with_name("packing.js").read_text(encoding="utf-8"),
        drawing_background=theme["colors"]["background"],
        context=context,
        intro=f"<p>{html.escape(intro)}</p>",
        nav_title=html.escape(nav_title),
        items="".join(items),
        body=body,
        resource=f'<div class="resource">{resource}</div>' if resource else "",
        inventory=inventory,
    )


def card(rel, kind, name, *, size=None, reason=None, title=None):
    base = Path(rel).with_suffix("")
    title = title or (TITLES[kind] if name == kind else f"{TITLES[kind]} · {name}")
    anchor = f"{kind}--{name}"
    item = f"<li>{link('#' + anchor, title)}</li>"
    if reason:
        return item, (
            f'<section id="{anchor}" class="omission"><h2>{html.escape(title)}</h2>'
            f"<p>{html.escape(reason)}</p>{link(rel, '생략 사유')}</section>"
        )
    width, height, drawing_height = size
    # Cards are thumbnails: the span follows the drawing's shape, the viewer shows it full size.
    span = "wide" if width >= 680 and width / drawing_height >= 2 else ""
    img = html.escape(f"{base}.svg", quote=True)
    label = html.escape(title, quote=True)
    return item, (
        f'<figure id="{anchor}" class="{span}" aria-label="{label}" style="--natural:{width}px;--aspect:{width / drawing_height:.8f}">'
        f'<figcaption><h2>{label}</h2><a href="{img}">SVG 원본</a></figcaption>'
        f'<div class="sheet" tabindex="0" '
        f'role="region" aria-label="{label} 확대 보기"><a href="{img}"><img src="{img}" '
        f'alt="{label}" width="{width}" height="{height}"></a></div></figure>'
    )


def grid(figures):
    return '<div class="diagram-grid">' + "".join(figures) + "</div>"


def app_section(kind):
    return "구현 상세" if kind in {"class", "component", "erd", "timing"} else "구조와 흐름"


def element_notes(model):
    for node in model["nodes"]:
        yield node["id"], node["label"], node["evidence"]
        for row in node["rows"]:
            yield node["id"] + "." + row["id"], row["label"], row["evidence"]
    for i, edge in enumerate(model["edges"], 1):
        src = edge["src"] + ("." + edge["src_port"] if edge.get("src_port") else "")
        dst = edge["dst"] + ("." + edge["dst_port"] if edge.get("dst_port") else "")
        yield f"{i}. {src} → {dst}", edge["label"], edge["evidence"]
    for lane in model.get("lanes", []):
        yield lane["id"], lane["label"], lane["evidence"]
        for event in lane["events"]:
            yield lane["id"] + "." + event["id"], event["label"], event["evidence"]


def notes(model, extra):
    if not extra:
        if model["kind"] == "timing":
            subjects = [lane["label"] for lane in model["lanes"]]
        else:
            subjects = [
                node["label"] for node in model["nodes"] if node.get("parent") is None
            ]
        extra = f"# {TITLES[model['kind']]}\n\n{', '.join(subjects)}의 {TITLES[model['kind']]}를 보여줍니다."
    rows = [extra.strip(), "", "## 요소별 코드 근거", ""]
    for key, label, evidence in element_notes(model):
        rows.append(f"- `{key}` {label} — `{evidence}`")
    return "\n".join(rows) + "\n"


def preview(repo, stage, run, include_erd=False):
    from render import render_diagram

    project = load_project(repo, stage)
    apps = {m["id"]: m for m in project["modules"] if m["role"] == "app"}
    allowed = {(a, k) for a, m in apps.items() for k in SETS[m["type"]]}
    entries = inputs(stage)
    sources = {}
    omitted = {}
    app_cards = {app: {"구조와 흐름": [], "구현 상세": []} for app in apps}
    repo_cards = []
    graph_nodes, graph_edges = set(), set()
    represented = set()
    evidence = {
        ref.split("#", 1)[0]
        for mod in project["modules"]
        for ref in [mod["manifest"], *mod["evidence"]]
    }
    evidence.update(
        item["evidence"].split("#", 1)[0]
        for item in project.get("external", []) + project["dependencies"]
    )
    current_index = repo / "docs" / "diagrams" / "index.html"
    baseline = sha(current_index) if current_index.is_file() else None
    # An invalid new preview must invalidate any previous permission to publish.
    review = stage / ".review.json"
    review.unlink(missing_ok=True)
    with tempfile.TemporaryDirectory(
        prefix="repo-diagrams-preview-", dir=stage.parent
    ) as work:
        out = Path(work) / "out"
        out.mkdir()
        for rel, path in entries.items():
            if rel in {"project.yml", "facts.yml"}:
                continue
            parts = Path(rel).parts
            stem, suffix = path.stem, path.suffix
            check_id(stem)
            if len(parts) == 1 and (
                stem == "module-dependency" or stem.startswith("module-dependency-")
            ):
                app, kind = None, "module-dependency"
            elif len(parts) == 3 and (parts[0], parts[1]) in allowed:
                app, kind = parts[:2]
            else:
                raise ValueError(f"유형별 고정 세트에 없는 경로: {rel}")
            if kind == "erd" and not include_erd and suffix in {".d2", ".md"}:
                continue
            expected = ".yaml" if kind == "timing" else ".d2"
            if suffix == ".md":
                if path.with_suffix(expected).is_file():
                    continue
                match = OMISSION.search(path.read_text())
                if not app or stem != kind or not match:
                    raise ValueError(
                        f"대응 원본 또는 '생략 사유: ...'가 필요합니다: {rel}"
                    )
                omitted[app, kind] = match[1]
            elif suffix == expected:
                sources[rel] = (app, kind)
                represented.add((app, kind))
            else:
                raise ValueError(f"허용하지 않은 확장자: {rel}")
        if not include_erd:
            for app, kind in allowed:
                if kind == "erd":
                    omitted[app, kind] = "ERD는 명시적으로 요청한 경우에 생성합니다."
        if represented & omitted.keys():
            raise ValueError("같은 종류 전체를 생성하면서 동시에 생략할 수 없습니다.")
        missing = allowed - represented - omitted.keys()
        if missing or (None, "module-dependency") not in represented:
            raise ValueError(
                f"종류별 원본 또는 생략 문서가 필요합니다: {sorted(missing)} / module-dependency"
            )
        sequence_targets = {app: set() for app in apps}
        for rel, (app, kind) in sources.items():
            if kind != "sequence":
                continue
            stem = entries[rel].stem
            markers = re.findall(
                r"^# target:[ \t]*(.*)$", entries[rel].read_text(), re.MULTILINE
            )
            target = check_id(markers[0].strip()) if markers else stem
            if len(markers) > 1 or (
                target != stem and not stem.startswith(target + "-")
            ):
                raise ValueError(f"{rel}: 분할 전 대상 ID와 파일명을 확인하세요.")
            sequence_targets[app].add(target)
            if len(sequence_targets[app]) > 5:
                raise ValueError(f"{app}: sequence 대상은 최대 5개입니다.")
        shutil.copyfile(entries["project.yml"], out / "project.yml")
        if "facts.yml" in entries:
            shutil.copyfile(entries["facts.yml"], out / "facts.yml")
        models = {rel: load_diagram(entries[rel], kind, repo) for rel, (_, kind) in sources.items()}
        details = {app: [] for app in apps}
        for rel, (app, kind) in sources.items():
            if kind in {"component", "class"}:
                details[app].append(models[rel])
        verify_detail(repo, details, {app for app, kind in allowed if kind == "class"})
        for rel, (app, kind) in sources.items():
            path = entries[rel]
            model = models[rel]
            evidence.update(ref.split("#", 1)[0] for _, _, ref in element_notes(model))
            evidence.update(ref.split("#", 1)[0] for pair in model.get("bindings", ()) for ref in pair)
            if app is None:
                graph_nodes.update(n["id"] for n in model["nodes"])
                graph_edges.update((e["src"], e["dst"]) for e in model["edges"])
            dest = out / rel
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(path, dest)
            extra = path.with_suffix(".md")
            dest.with_suffix(".md").write_text(
                notes(model, extra.read_text() if extra.exists() else "")
            )
            size = render_diagram(
                model, dest.with_suffix(".svg"), dest.with_suffix(".png")
            )
            cards = app_cards[app][app_section(kind)] if app else repo_cards
            cards.append(
                card(
                    Path(rel).relative_to(app) if app else rel,
                    kind,
                    path.stem,
                    size=size,
                    title=model.get("title"),
                )
            )
        ids = {m["id"] for m in project["modules"] + project.get("external", [])}
        deps = {(d["from"], d["to"]) for d in project["dependencies"]}
        if (graph_nodes, graph_edges) != (ids, deps):
            raise ValueError(
                "module-dependency의 모듈·외부 시스템·의존 관계와 project.yml이 다릅니다."
            )
        for (app, kind), reason in sorted(omitted.items()):
            rel = f"{app}/{kind}/{kind}.md"
            (out / rel).parent.mkdir(parents=True, exist_ok=True)
            if kind == "erd" and not include_erd:
                (out / rel).write_text(f"# 데이터베이스 스키마\n\n생략 사유: {reason}\n")
            else:
                shutil.copyfile(entries[rel], out / rel)
                app_cards[app][app_section(kind)].append(card(f"{kind}/{kind}.md", kind, kind, reason=reason))
        links = []
        for app, module in sorted(apps.items()):
            app_type = {"app": "프런트엔드", "webapi": "웹 API", "worker": "워커"}[
                module["type"]
            ]
            links.append(
                f'<li><a href="{app}/index.html">{app}<small>{app_type}</small></a></li>'
            )
            items, sections = [], []
            for heading, cards in app_cards[app].items():
                if cards:
                    nav, figures = zip(*cards)
                    items.extend(nav)
                    sections.append(f'<section class="sample"><div class="sample-head"><h2>{heading}</h2></div>{grid(figures)}</section>')
            context = (
                link("../index.html", "저장소 개요")
                + f"<span>{app_type}</span>"
                + link("version.txt", run["version"])
            )
            (out / app / "index.html").write_text(
                page(
                    app,
                    context=context,
                    intro=module["reason"],
                    nav_title="목차",
                    items=items,
                    body="".join(sections),
                )
            )
            (out / app / "version.txt").write_text(run["version"] + "\n")
        managed = {p: sha(f) for p, f in files(out).items()}
        inventory = REPORT_TAG + json.dumps(managed, sort_keys=True) + "</script>"
        module_count = len(project["modules"])
        (out / "index.html").write_text(
            page(
                "저장소 구조도",
                byline="by repo-diagrams",
                context=f'<span class="revision">커밋 {html.escape(run["version"])}</span>',
                intro=f"앱 {len(apps)}개 · 공통 모듈 {module_count - len(apps)}개",
                nav_title="앱 목록",
                items=links,
                resource=link("project.yml", "모듈과 분류 근거")
                + (" · " + link("facts.yml", "의존 관계 추출 기록") if "facts.yml" in entries else ""),
                body=grid(figure for _, figure in repo_cards),
                inventory=inventory,
            )
        )
        target = stage / ".preview"
        if target.exists():
            if target.is_symlink():
                raise ValueError("잘못된 preview 경로")
            shutil.rmtree(target)
        os.replace(out, target)
        review.write_text(
            json.dumps(
                {
                    "baseline": baseline,
                    "evidence": {p: sha(repo / p) for p in sorted(evidence)},
                    "sources": {p: sha(f) for p, f in entries.items()},
                    "outputs": dict(
                        managed, **{"index.html": sha(target / "index.html")}
                    ),
                    "omitted": {f"{a}/{k}": v for (a, k), v in omitted.items()},
                }
            )
        )
    print(stage / ".preview")


def prior_files(root):
    index = root / "index.html"
    if not index.exists():
        return {}
    content = index.read_text()
    if REPORT_TAG not in content:
        raise ValueError("기존 index.html의 생성 주체를 확인할 수 없습니다.")
    managed = json.loads(content.split(REPORT_TAG, 1)[1].split("</script>", 1)[0])
    if not isinstance(managed, dict):
        raise ValueError("기존 index.html의 파일 목록이 손상되었습니다.")
    for name, digest in managed.items():
        p = Path(name)
        if not isinstance(digest, str) or not re.fullmatch("[a-f0-9]{64}", digest):
            raise ValueError("기존 파일 목록의 해시가 손상되었습니다.")
        if (
            p.is_absolute()
            or ".." in p.parts
            or str(p) != name
            or not (
                name in {"project.yml", "facts.yml"}
                or re.fullmatch(
                    r"module-dependency(?:-[a-z0-9-]+)?\.(d2|svg|png|md)", name
                )
                or len(p.parts) == 2
                and p.name in {"index.html", "version.txt"}
                or len(p.parts) == 3
                and p.parts[1] in CATALOG
                and p.suffix in {".d2", ".yaml", ".svg", ".png", ".md"}
            )
        ):
            raise ValueError(f"생성 목록에 잘못된 경로가 있습니다: {name}")
    managed["index.html"] = sha(index)
    return managed


def publish(repo, stage):
    review = json.loads((stage / ".review.json").read_text())
    prepared = stage / ".preview"
    if review["sources"] != {p: sha(f) for p, f in inputs(stage).items()} or review[
        "outputs"
    ] != {p: sha(f) for p, f in files(prepared).items()}:
        raise ValueError("검토 대상이 바뀌었습니다. preview를 다시 실행하세요.")
    if any(sha(repo / p) != digest for p, digest in review["evidence"].items()):
        raise ValueError(
            "근거 파일이 바뀌었습니다. 원본을 확인하고 preview를 다시 실행하세요."
        )
    root = repo / "docs" / "diagrams"
    if root.resolve() != root:
        raise ValueError(f"출력 디렉터리에 심볼릭 링크가 있습니다: {root}")
    root.mkdir(parents=True, exist_ok=True)
    lock = root / ".repo-diagrams-publish"
    lock.mkdir()
    try:
        old, new = prior_files(root), review["outputs"]
        if old.get("index.html") not in {review["baseline"], new["index.html"]}:
            raise ValueError(
                "다른 실행이 문서를 갱신했습니다. 경로와 대상을 대조하고 preview를 다시 실행하세요."
            )
        changes = {
            "created": [],
            "replaced": [],
            "deleted": [],
            "omitted": review["omitted"],
        }
        actions = []
        for rel in sorted(
            old.keys() | new.keys(), key=lambda name: (name == "index.html", name)
        ):
            dest = root / rel
            if dest.resolve() != dest or dest.exists() and not dest.is_file():
                raise ValueError(f"출력 경로 충돌: {dest}")
            existing = sha(dest) if dest.exists() else None
            if existing == new.get(rel):
                continue
            if existing and existing != old.get(rel):
                raise ValueError(
                    f"직접 수정했거나 관리 대상이 아닌 파일이 있습니다: {rel}"
                )
            action = (
                "deleted" if rel not in new else "replaced" if existing else "created"
            )
            changes[action].append(rel)
            actions.append((rel, action))
        applied = []
        try:
            for rel, action in actions:
                dest, backup = root / rel, lock / "backup" / rel
                if action != "created":
                    backup.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(dest, backup)
                if action == "deleted":
                    dest.unlink()
                else:
                    dest.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(prepared / rel, lock / "next")
                    os.replace(lock / "next", dest)
                applied.append((rel, action))
        except BaseException:
            for rel, action in reversed(applied):
                if action == "created":
                    (root / rel).unlink()
                else:
                    os.replace(lock / "backup" / rel, root / rel)
            raise
        for rel in changes["deleted"]:
            folder = (root / rel).parent
            while folder != root and folder.is_dir() and not any(folder.iterdir()):
                folder.rmdir()
                folder = folder.parent
    finally:
        shutil.rmtree(lock)
    print(json.dumps(changes, ensure_ascii=False, indent=2))


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("action", choices=("classify", "preview", "publish"))
    cli.add_argument("repo", type=Path)
    cli.add_argument("stage", type=Path)
    cli.add_argument("--include-erd", action="store_true", help="명시적으로 요청한 ERD를 preview에 포함")
    args = cli.parse_args()
    repo, stage = args.repo.resolve(), args.stage.resolve()
    try:
        run = json.loads((stage / ".run.json").read_text())
        if run["repo"] != str(repo) or run["head"] != git(repo, "rev-parse", "HEAD"):
            raise ValueError(
                "작업 대상 또는 HEAD가 바뀌었습니다. preflight부터 다시 실행하세요."
            )
        if args.action != "publish":
            project = load_project(repo, stage)
            print("\n".join(check_facts(repo, stage, project)), file=sys.stderr)
        if args.action == "classify":
            print(describe(project))
        elif args.action == "preview":
            preview(repo, stage, run, args.include_erd)
        else:
            publish(repo, stage)
    except (OSError, ValueError, KeyError, TypeError, yaml.YAMLError) as exc:
        cli.exit(1, f"{exc}\n")


if __name__ == "__main__":
    main()
