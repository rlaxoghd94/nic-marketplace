"""Exercise real preflight, classification, rendering and publishing on fixture repositories."""
import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import unquote, urlsplit

import yaml

TESTS = Path(__file__).resolve().parent
SCRIPTS = TESTS.parent / "skills" / "repo-diagrams" / "scripts"
FIXTURES = TESTS / "fixtures"


def invoke(*args, ok=True):
    result = subprocess.run(args, text=True, capture_output=True, timeout=120)
    if (result.returncode == 0) != ok:
        raise AssertionError(f"{args} returned {result.returncode}\n{result.stdout}\n{result.stderr}")
    return result


class Links(HTMLParser):
    def __init__(self):
        super().__init__()
        self.targets = []
        self.ids = []

    def handle_starttag(self, tag, attrs):
        self.ids.extend(value for key, value in attrs if key == "id")
        self.targets.extend(value for key, value in attrs if key in {"href", "src"})


def file_names(root):
    return {path.relative_to(root) for path in root.rglob("*") if path.is_file()}


class WorkflowTest(unittest.TestCase):
    def checkout(self, work, fixture):
        repo = work / "repo"
        shutil.copytree(fixture / "repo", repo)
        invoke("git", "init", "-q", repo)
        invoke("git", "-C", repo, "add", ".")
        invoke("git", "-C", repo, "-c", "user.name=Fixtures", "-c", "user.email=fixtures@example.invalid",
               "-c", "commit.gpgsign=false", "-c", "core.hooksPath=/dev/null", "commit", "-qm",
               "[Sample][TST] Initialize fixture repository",
               "-m", "[Detail] Establish a clean revision for diagram workflow tests.")
        return repo

    def prepare(self, repo, fixture, stage):
        version = invoke(sys.executable, SCRIPTS / "preflight.py", repo, stage).stdout.strip()
        shutil.copytree(fixture / "input", stage, dirs_exist_ok=True)
        return version

    def cli(self, action, repo, stage, ok=True):
        return invoke(sys.executable, SCRIPTS / "publish.py", action, repo, stage, ok=ok)

    def check_links(self, folder):
        for index in folder.rglob("*.html"):
            links = Links()
            links.feed(index.read_text())
            self.assertEqual(len(links.ids), len(set(links.ids)), index)
            self.assertTrue(links.targets, index)
            for target in links.targets:
                url = urlsplit(target)
                self.assertFalse(url.scheme or url.netloc or url.path.startswith("/"), target)
                if url.fragment and not url.path:
                    self.assertIn(unquote(url.fragment), links.ids, (index, target))
                path = (index.parent / unquote(url.path)).resolve() if url.path else index
                self.assertTrue(path.is_relative_to(folder) and path.is_file(), (index, target))

    def expected_files(self, stage, project):
        expected = {Path("project.yml"), Path("index.html")}
        if (stage / "facts.yml").is_file():
            expected.add(Path("facts.yml"))
        for module in project["modules"]:
            if module["role"] == "app":
                expected.update(Path(module["id"]) / name for name in ("index.html", "version.txt"))
        for path in stage.rglob("*"):
            rel = path.relative_to(stage)
            if rel.parts[0].startswith(".") or not path.is_file():
                continue
            if path.suffix in (".d2", ".yaml"):
                expected.update(rel.with_suffix(ext) for ext in (path.suffix, ".svg", ".png", ".md"))
            elif path.suffix == ".md":
                expected.add(rel)
        return expected

    def test_fixtures_twice(self):
        for fixture in sorted(FIXTURES.iterdir()):
            with self.subTest(fixture=fixture.name), tempfile.TemporaryDirectory() as tmp:
                work = Path(tmp).resolve()
                repo = self.checkout(work, fixture)
                head = invoke("git", "-C", repo, "rev-parse", "HEAD").stdout.strip()[:7]
                docs = repo / "docs" / "diagrams"
                first_svgs = {}
                for number, version in enumerate((head, head + "-dirty")):
                    stage = work / f"stage-{number}"
                    self.assertEqual(self.prepare(repo, fixture, stage), version)
                    project = yaml.safe_load((stage / "project.yml").read_text())
                    classification = self.cli("classify", repo, stage).stdout
                    for module in project["modules"]:
                        self.assertIn(module["id"], classification)
                        self.assertIn(module["reason"], classification)
                    invoke(sys.executable, SCRIPTS / "publish.py", "preview", repo, stage, "--include-erd")
                    preview = stage / ".preview"
                    expected = self.expected_files(stage, project)
                    self.assertEqual(file_names(preview), expected)
                    if number == 0:
                        self.assertFalse(docs.exists())
                    report = json.loads(self.cli("publish", repo, stage).stdout)
                    if number == 0:
                        self.assertEqual(set(map(Path, report["created"])), expected)
                    self.assertEqual(file_names(docs), expected)
                    for rel in expected:
                        self.assertEqual((preview / rel).read_bytes(), (docs / rel).read_bytes(), rel)
                    self.check_links(docs)
                    self.assertIn('<h1>저장소 구조도 <small lang="en">by repo-diagrams</small></h1>',
                                  (docs / "index.html").read_text())
                    for module in project["modules"]:
                        app = docs / module["id"]
                        if module["role"] == "app":
                            self.assertIn(f'<h1>{module["id"]}</h1>', (app / "index.html").read_text())
                            self.assertEqual((app / "version.txt").read_text().strip(), version)
                        else:
                            self.assertFalse(app.exists())
                    svgs = {rel: (docs / rel).read_bytes() for rel in expected if rel.suffix == ".svg"}
                    self.assertTrue(svgs)
                    if number == 0:
                        first_svgs = svgs
                        (repo / "local-change.txt").write_text("uncommitted work\n")
                    else:
                        self.assertEqual(first_svgs, svgs)

    def test_preview_checks_factory_coverage_across_detail_sheets(self):
        fixture = FIXTURES / "single-api"
        with tempfile.TemporaryDirectory() as tmp:
            work = Path(tmp).resolve()
            repo = self.checkout(work, fixture)
            (repo / "exporters.py").write_text(
                "class Exporter:\n    def export(self, invoice): pass\n"
                "class CsvExporter(Exporter): pass\nclass JsonExporter(Exporter): pass\n"
                "def create_exporter(kind) -> Exporter:\n"
                "    if kind == 'csv': return CsvExporter()\n    return JsonExporter()\n"
            )
            stage = work / "stage"
            self.prepare(repo, fixture, stage)
            app = stage / "billing-api"
            def node(symbol, body=""):
                return f'{symbol}: "{symbol}" {{\n  tooltip: "exporters.py#{symbol}"\n{body}}}\n'
            def sheet(kind, slug, body):
                (app / kind / (slug + ".d2")).write_text("direction: down\n" + body)

            factory = node("create_exporter") + node("CsvExporter")
            sheet("component", "component-export", factory)
            self.assertIn("JsonExporter", self.cli("preview", repo, stage, ok=False).stderr)
            sheet("component", "component-json", node("JsonExporter"))
            member = 'export(): "None" {\n tooltip: "exporters.py#Exporter.export"\n}\n'
            contract = node("Exporter", "shape: class\n" + member)
            sheet("class", "class-export", contract)
            self.assertIn("인자 누락: invoice", self.cli("preview", repo, stage, ok=False).stderr)
            contract = contract.replace('export(): "None"', 'export(): "(invoice)"')
            sheet("class", "class-export", contract)
            self.assertIn("구현체 누락", self.cli("preview", repo, stage, ok=False).stderr)
            types = "".join(node(n, "shape: class\n") for n in ("CsvExporter", "JsonExporter"))
            sheet("class", "class-export", contract + types)
            self.assertIn("상속·구현 관계 누락", self.cli("preview", repo, stage, ok=False).stderr)
            links = "".join(f'{n} -> Exporter: "extends" {{\n tooltip: "exporters.py#{n}"\n}}\n'
                            for n in ("CsvExporter", "JsonExporter"))
            sheet("class", "class-export", contract + types + links)
            self.cli("preview", repo, stage)
            self.assertTrue((stage / ".preview/billing-api/class/class-export.svg").is_file())

    def test_stale_preview_and_removed_target(self):
        fixture = FIXTURES / "single-api"
        with tempfile.TemporaryDirectory() as tmp:
            work = Path(tmp).resolve()
            repo = self.checkout(work, fixture)
            stage = work / "stage"
            self.prepare(repo, fixture, stage)
            self.cli("preview", repo, stage)
            self.cli("publish", repo, stage)
            docs = repo / "docs" / "diagrams"
            self.assertFalse((docs / "billing-api/erd/erd.svg").exists())
            self.assertIn("명시적으로 요청", (docs / "billing-api/erd/erd.md").read_text())
            self.assertIn("청구서 조회의 HTTP·저장 계층", (docs / "billing-api/index.html").read_text())
            self.assertIn("청구서 조회의 HTTP·저장 계층", (docs / "billing-api/component/component.svg").read_text())
            evidence = repo / "api.py"
            original = evidence.read_bytes()
            evidence.write_bytes(original + b"\n# working-tree edit after review\n")
            self.cli("publish", repo, stage, ok=False)
            evidence.write_bytes(original)
            personal = docs / "personal.md"
            personal.write_text("Keep my notes.\n")
            old = Path("billing-api/sequence/list-invoices.d2")
            new = old.with_name("fetch-invoices.d2")
            (stage / old).rename(stage / new)
            self.cli("publish", repo, stage, ok=False)
            self.assertTrue((docs / old).is_file())
            self.assertFalse((docs / new).exists())
            self.cli("preview", repo, stage)
            report = json.loads(self.cli("publish", repo, stage).stdout)
            deleted = {old.with_suffix(ext) for ext in (".d2", ".md", ".svg", ".png")}
            self.assertEqual(set(map(Path, report["deleted"])), deleted)
            self.assertEqual(set(map(Path, report["created"])), {new.with_suffix(p.suffix) for p in deleted})
            self.assertTrue(deleted.isdisjoint(file_names(docs)))
            self.assertEqual(personal.read_text(), "Keep my notes.\n")
            self.check_links(docs)

    def test_five_sequence_targets_allow_additional_split_sheets(self):
        fixture = FIXTURES / "single-api"
        with tempfile.TemporaryDirectory() as tmp:
            work = Path(tmp).resolve()
            repo = self.checkout(work, fixture)
            stage = work / "stage"
            self.prepare(repo, fixture, stage)
            folder = stage / "billing-api/sequence"
            source = (folder / "list-invoices.d2").read_text()
            for i in range(5):
                (folder / f"flow-{i}.d2").write_text(source)
            result = self.cli("preview", repo, stage, ok=False)
            self.assertIn("최대 5개", result.stderr)
            (folder / "flow-4.d2").unlink()
            (folder / "list-invoices-details.d2").write_text("# target: list-invoices\n" + source)
            self.cli("preview", repo, stage)

    def test_multiple_primary_types_rejected(self):
        fixture = FIXTURES / "worker-workspace"
        with tempfile.TemporaryDirectory() as tmp:
            work = Path(tmp).resolve()
            repo = self.checkout(work, fixture)
            stage = work / "stage"
            self.prepare(repo, fixture, stage)
            path = stage / "project.yml"
            project = yaml.safe_load(path.read_text())
            app = next(module for module in project["modules"] if module["role"] == "app")
            app["type"] = ["worker", "webapi"]
            path.write_text(yaml.safe_dump(project, allow_unicode=True))
            self.cli("classify", repo, stage, ok=False)
            self.cli("preview", repo, stage, ok=False)
            self.assertFalse((repo / "docs" / "diagrams").exists())


if __name__ == "__main__":
    unittest.main()
