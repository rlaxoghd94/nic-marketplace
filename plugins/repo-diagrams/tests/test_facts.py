"""Check extracted dependency facts against the inventory without rendering."""
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import yaml

SCRIPTS = Path(__file__).resolve().parents[1] / "skills/repo-diagrams/scripts"
sys.path.insert(0, str(SCRIPTS))

from facts import check_facts  # noqa: E402
from project import load_project  # noqa: E402


def module(mid, path, **extra):
    return dict(
        id=mid, path=path, role="common", manifest=f"{path}/package.json",
        reason="테스트 모듈", evidence=[f"{path}/package.json"], **extra,
    )


class FactsTest(unittest.TestCase):
    def setUp(self):
        self.work = tempfile.TemporaryDirectory()
        root = Path(self.work.name).resolve()
        self.repo, self.stage = root / "repo", root / "stage"
        self.stage.mkdir()
        for name, text in {
            "apps/web/package.json": '{"dependencies": {"@shop/money": "workspace:*"}}',
            "packages/money/package.json": '{"name": "@shop/money"}',
            "packages/kit/package.json": '{"name": "kit"}',
            "README.md": "sample",
        }.items():
            path = self.repo / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text)
        subprocess.run(["git", "init", "-q", self.repo], check=True)
        subprocess.run(["git", "-C", self.repo, "add", "."], check=True)
        self.modules = [
            module("web", "apps/web"), module("money", "packages/money"), module("kit", "packages/kit"),
        ]
        self.deps = [{"from": "web", "to": "money", "evidence": "apps/web/package.json"}]
        self.run_record = {"id": "ws", "method": "builtin", "command": "pnpm list -r", "covers": ["web"]}

    def tearDown(self):
        self.work.cleanup()

    def check(self, edges=None, facts=True):
        (self.stage / "project.yml").write_text(
            yaml.safe_dump({"modules": self.modules, "dependencies": self.deps}, allow_unicode=True)
        )
        if facts:
            (self.stage / "facts.yml").write_text(
                yaml.safe_dump({"extraction": [self.run_record], "edges": edges or []}, allow_unicode=True)
            )
        return "\n".join(check_facts(self.repo, self.stage, load_project(self.repo, self.stage)))

    def test_report_counts_origin_and_file_coverage(self):
        report = self.check([{"from": "web", "to": "money", "by": "ws"}])
        self.assertIn("추적 파일 4개 중 3개", report)
        self.assertIn("모듈 밖 상위 경로: README.md 1개", report)
        self.assertIn("내장 명령 1개", report)
        self.assertIn("기계 추출 범위 밖의 모듈: kit, money", report)

    def test_absent_facts_counts_everything_manual(self):
        report = self.check(facts=False)
        self.assertIn("facts.yml이 없습니다", report)
        self.assertIn("수동 1개", report)

    def test_extracted_edge_must_be_drawn_or_omitted(self):
        edges = [{"from": "web", "to": "money", "by": "ws"}, {"from": "web", "to": "kit", "by": "ws"}]
        with self.assertRaisesRegex(ValueError, "web → kit"):
            self.check(edges)
        edges[1]["omit"] = "테스트 전용"
        self.check(edges)
        self.deps.append({"from": "web", "to": "kit", "evidence": "apps/web/package.json"})
        with self.assertRaisesRegex(ValueError, "omit으로 생략한"):
            self.check(edges)

    def test_edge_needs_a_covering_extraction(self):
        with self.assertRaisesRegex(ValueError, "covers"):
            self.check([{"from": "money", "to": "kit", "by": "ws"}])
        self.run_record.pop("command")
        with self.assertRaisesRegex(ValueError, "command"):
            self.check()

    def test_manifest_name_without_dependency_warns(self):
        self.deps.clear()
        self.assertIn("apps/web/package.json에 money의 이름 'money'", self.check())
        self.modules[1]["names"] = ["@shop/money"]
        self.assertIn("money의 이름", self.check())
        self.deps.append({"from": "web", "to": "money", "evidence": "apps/web/package.json"})
        self.assertNotIn("money의 이름", self.check())


if __name__ == "__main__":
    unittest.main()
