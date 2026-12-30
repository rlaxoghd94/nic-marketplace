"""Tests for health_map.py. The ones about files build a scratch git repository.

    python3 -m unittest discover -s scripts -p 'test_health_map.py' -v
"""
import dataclasses
import os
import subprocess
import tempfile
import unittest

import health_map
from health_base import HealthError

MAP = """# api
기준: 커밋 abc1234, 2026-12-29

## 하는 일
주문을 받는다.

## 진입점
| 위치 | 무엇 |
| --- | --- |
| app/main.py:1 | HTTP 서버 |

## 영역
| 영역 | 경로 | 역할 | 기대는 영역 | 메모 |
| --- | --- | --- | --- | --- |
| routes | app/routes/** | entry | core | |
| core | app/**, lib/*.py | core | | |

## 프로젝트 설정
| 경로 | 무엇을 정하나 |
| --- | --- |
| pyproject.toml | 의존성과 ruff |

## 보지 않는 것
| 경로 | 이유 |
| --- | --- |
| docs/** | 생성된 문서 |

## 고칠 것
"""

MAP_EN = """# api
Base: commit abc1234, 2026-12-29

## Purpose
주문을 받는다.

## Entry points
| Where | What |
| --- | --- |
| app/main.py:1 | HTTP 서버 |

## Areas
| Area | Paths | Role | Needs | Note |
| --- | --- | --- | --- | --- |
| routes | app/routes/** | entry | core | |
| core | app/**, lib/*.py | core | | |

## Project settings
| Paths | What it decides |
| --- | --- |
| pyproject.toml | 의존성과 ruff |

## Not looked at
| Paths | Why |
| --- | --- |
| docs/** | 생성된 문서 |

## To fix
"""

FILES = ["app/routes/a.py", "app/b.py", "pyproject.toml"]  # every area and settings row has one


def area(name, *paths, role="core", needs=(), note=""):
    return {"name": name, "paths": list(paths), "role": role, "needs": list(needs), "note": note}


class FormatTest(unittest.TestCase):
    def refused(self, text, line, words=""):
        with self.assertRaises(HealthError) as caught:
            health_map.parse_map(text)
        self.assertRegex(str(caught.exception), r"^map\.md:%d: .*%s" % (line, words))

    def test_reads_every_part(self):
        m = health_map.parse_map(MAP)
        self.assertEqual((m.commit, m.date, m.purpose), ("abc1234", "2026-12-29", ["주문을 받는다."]))
        self.assertEqual(m.entries, [{"where": "app/main.py:1", "what": "HTTP 서버"}])
        self.assertEqual(m.areas, [area("routes", "app/routes/**", role="entry", needs=["core"]),
                                   area("core", "app/**", "lib/*.py")])
        self.assertEqual(m.settings, [{"paths": ["pyproject.toml"], "what": "의존성과 ruff"}])
        self.assertEqual(m.excluded, [{"paths": ["docs/**"], "why": "생성된 문서"}])
        self.assertEqual(m.fixes, [])

    def test_round_trip_in_both_languages(self):
        self.assertEqual(health_map.render_map("api", health_map.parse_map(MAP), "ko"), MAP)
        self.assertEqual(health_map.render_map("api", health_map.parse_map(MAP_EN), "en"), MAP_EN)
        self.assertEqual(health_map.parse_map(MAP_EN), health_map.parse_map(MAP))

    def test_round_trip_of_pipes_fixes_paragraphs_and_an_unknown_commit(self):
        m = health_map.Map(purpose=["first", "", "second"], areas=[area("a|b", "x/**", note="p | q")],
                           fixes=["tools/gen.py is generated"])
        self.assertEqual(health_map.parse_map(health_map.render_map("api", m, "en")), m)

    def test_windows_line_ends(self):
        self.assertEqual(health_map.parse_map(MAP.replace("\n", "\r\n")), health_map.parse_map(MAP))

    def test_unknown_role_names_its_line(self):
        self.refused(MAP.replace("| core | app/**, lib/*.py | core |", "| core | app/**, lib/*.py | main |"), 16, "main")

    def test_unreadable_lines_name_their_line(self):
        for old, new, line in (("# api", "api", 1),
                               ("기준: 커밋 abc1234, 2026-12-29", "기준: abc1234", 2),
                               ("주문을 받는다.", "##진입점", 5),
                               ("## 진입점", "## 입구", 7),
                               ("## 진입점\n", "", 7),  # its table would become part of the purpose
                               ("| 위치 | 무엇 |", "| 위치 | 뭔가 |", 8),
                               ("| app/main.py:1 | HTTP 서버 |", "| app/main.py:1 |", 10),
                               ("| routes | app/routes/** |", "| routes | |", 15),
                               ("| routes | app/routes/** |", "| | app/routes/** |", 15),
                               ("| docs/** | 생성된 문서 |", "docs/**", 26),
                               ("## 고칠 것\n", "## 고칠 것\n고칠 줄\n", 29)):
            with self.subTest(new=new):
                self.assertIn(old, MAP)
                self.refused(MAP.replace(old, new, 1), line)

    def test_a_map_without_its_first_lines_is_refused(self):
        self.refused("", 1)
        self.refused("# api\n", 2)

    def test_the_error_is_in_the_language_of_the_map(self):
        self.refused(MAP.replace("| 위치 |", "| x |"), 8, "읽을 수 없는")
        self.refused(MAP_EN.replace("| Where |", "| x |"), 8, "cannot be read")


class MatchTest(unittest.TestCase):
    def test_matches(self):
        for pattern, path, expected in (("lib/*.py", "lib/x.py", True), ("lib/*.py", "lib/sub/y.py", False),
                                        ("app", "app/x/y.py", True), ("app/", "app/x/y.py", True),
                                        ("app", "apple/x.py", False), ("app", "src/app/x.py", False),
                                        ("app/**", "app/x/y.py", True), ("app/**", "app", False),
                                        ("setup.py", "setup.py", True), ("setup.py", "setupXpy", False),
                                        ("**/test_*.py", "test_a.py", True), ("**/test_*.py", "a/b/test_a.py", True),
                                        ("a/**/z.py", "a/z.py", True), ("a/**/z.py", "a/b/c/z.py", True),
                                        ("a/*/", "a/b/c.py", True), ("a/*/", "a/c.py", False),
                                        ("**", "a/b", True), ("app/[id]/*.ts", "app/[id]/page.ts", True)):
            with self.subTest(pattern=pattern, path=path):
                self.assertIs(health_map.matches(pattern, path), expected)

    def test_first_matching_row_wins(self):
        m = health_map.parse_map(MAP)
        got = health_map.assign(m, ["app/routes/a.py", "app/b.py", "lib/x.py", "lib/sub/y.py", "pyproject.toml",
                                    "docs/i.md"])
        self.assertEqual(got, {"app/routes/a.py": ("area", "routes"), "app/b.py": ("area", "core"),
                               "lib/x.py": ("area", "core"), "pyproject.toml": ("settings", ""),
                               "docs/i.md": ("excluded", "")})


class ProblemsTest(unittest.TestCase):
    def problems(self, areas, paths):
        return health_map.problems(health_map.Map(areas=areas), paths)

    def test_a_good_map_has_none(self):
        self.assertEqual(health_map.problems(health_map.parse_map(MAP), FILES), [])

    def test_unmatched_file_and_empty_row_are_problems(self):
        m = health_map.parse_map(MAP)
        # No row matches lib/sub/y.py and no file is in routes. An empty row of what is not looked at is no problem.
        found = health_map.problems(m, ["app/b.py", "lib/sub/y.py", "pyproject.toml"])
        self.assertEqual(len(found), 2)
        self.assertIn("lib/sub/y.py", found[0])
        self.assertIn("routes", found[1])

    def test_a_row_whose_files_are_all_taken_above_it_is_a_problem(self):
        found = self.problems([area("all", "**"), area("late", "app/**")], ["app/a.py"])
        self.assertEqual(len(found), 1)
        self.assertIn("late", found[0])

    def test_role_needs_and_repeated_name(self):
        for areas, word in (([area("a", "a/**", role="main")], "main"),
                            ([area("a", "a/**", needs=["gone"])], "gone"),
                            ([area("twice", "a/**"), area("twice", "b/**")], "twice")):
            with self.subTest(word=word):
                found = self.problems(areas, ["a/x.py", "b/x.py"][:len(areas)])
                self.assertEqual(len(found), 1)
                self.assertIn(word, found[0])

    def test_forty_areas_at_most(self):
        areas = [area("a%d" % n, "a%d/**" % n) for n in range(41)]
        paths = ["a%d/x.py" % n for n in range(41)]
        self.assertEqual(self.problems(areas[:40], paths[:40]), [])
        found = self.problems(areas, paths)
        self.assertEqual(len(found), 1)
        self.assertIn("41", found[0])


class RepositoryTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.top = folder.name
        subprocess.run(["git", "init", "-q", self.top], check=True)

    def write(self, path, content="x\n"):
        full = os.path.join(self.top, path)
        os.makedirs(os.path.dirname(full), exist_ok=True)
        with open(full, "wb") as f:
            f.write(content if isinstance(content, bytes) else content.encode())

    def test_candidates(self):
        kept = ["Dockerfile", "docs/a.md", "src/a.py", "src/mock/b.py", "tests/fixtures/x.json", ".gitattributes"]
        for path in kept[:-1] + ["logo.png", "font.woff2", "package-lock.json", "uv.lock", "node_modules/x.js",
                                 "web/node_modules/y.js", ".the-factory/PROJECT.md", "gen/api.py"]:
            self.write(path)
        self.write(".gitattributes", "gen/** linguist-generated\n")
        self.write("data.bin", b"a\0b")
        os.symlink("src/a.py", os.path.join(self.top, "link.py"))
        self.assertEqual(sorted(health_map.candidates(self.top)), sorted(kept))

    def test_files_that_no_brief_can_name(self):
        for name in ("src/a.py", "two  spaces.py", "가.py"):
            self.write(name)
        odd = ["a\nb.py", "c\rd.py", "e\u2028f.py", " lead.py", "src/trail.py "]
        for name in odd:
            self.write(name)
        self.assertEqual(sorted(health_map.candidates(self.top)), ["src/a.py", "two  spaces.py", "가.py"])
        self.assertEqual(sorted(health_map.unnameable(self.top)), sorted(odd))

    def test_not_stale_while_uncommitted_settings_stay_the_same(self):
        m = health_map.parse_map(MAP)
        self.write("pyproject.toml", "[project]\n")
        hashes = health_map.setting_hashes(m, FILES, self.top)
        self.assertEqual(list(hashes), ["pyproject.toml"])
        self.assertEqual(health_map.stale(m, FILES, self.top, hashes), [])

    def test_stale_for_each_reason(self):
        m = health_map.parse_map(MAP)
        self.write("pyproject.toml", "[project]\n")
        hashes = health_map.setting_hashes(m, FILES, self.top)
        for paths, recorded, word in ((FILES + ["new/x.py"], hashes, "new/x.py"),
                                      (FILES[1:], hashes, "routes"),
                                      (FILES, {"pyproject.toml": "0"}, "pyproject.toml"),
                                      (FILES, {}, "pyproject.toml"),
                                      (FILES, dict(hashes, **{"setup.cfg": "0"}), "setup.cfg")):
            with self.subTest(word=word, recorded=recorded):
                reasons = health_map.stale(m, paths, self.top, recorded)
                self.assertEqual(len(reasons), 1)
                self.assertIn(word, reasons[0])
        self.write("pyproject.toml", "[tool.ruff]\n")
        self.assertEqual(len(health_map.stale(m, FILES, self.top, hashes)), 1)

    def test_fixes_alone_do_not_make_it_stale(self):
        m = health_map.parse_map(MAP + "- look at tools\n")
        self.assertEqual(m.fixes, ["look at tools"])
        self.write("pyproject.toml")
        self.assertEqual(health_map.stale(m, FILES, self.top, health_map.setting_hashes(m, FILES, self.top)), [])

    def test_folder_summary(self):
        paths = ["README.md", "Dockerfile", "src/a.py", "src/core/b.py", "src/core/deep/c.PY", "src/core/deep/d.json"]
        for path in paths:
            self.write(path, "12345")
        self.assertEqual(health_map.folder_summary(self.top, paths), [
            {"folder": ".", "files": 2, "bytes": {".md": 5, "": 5}},
            {"folder": "src", "files": 1, "bytes": {".py": 5}},
            {"folder": "src/core", "files": 3, "bytes": {".py": 10, ".json": 5}}])
        self.assertEqual([row["folder"] for row in health_map.folder_summary(self.top, paths, depth=1)], [".", "src"])


class MergeTest(unittest.TestCase):
    def setUp(self):
        self.old = health_map.Map(
            "old", "2026-01-01", ["Takes orders."], [{"where": "app/main.py:1", "what": "server"}],
            [area("routes", "app/routes/**", role="entry", note="by hand"), area("core", "app/**", note="mine, too")],
            [{"paths": ["pyproject.toml"], "what": "by hand"}], [{"paths": ["docs/**"], "why": "by hand"}], ["a fix"])

    def test_only_touched_rows_change(self):
        new = health_map.Map(
            "new", "2026-02-02", ["Reworded."], [{"where": "app/main.py:1", "what": "reworded"}],
            [area("routes", "app/routes/**", role="entry", note="reworded"), area("core", "app/**", "lib/**")],
            [{"paths": ["pyproject.toml"], "what": "reworded"}], [], [])
        before = dataclasses.asdict(self.old)
        got = health_map.merge_update(self.old, new, {"core"})
        self.assertEqual((got.commit, got.date, got.fixes), ("new", "2026-02-02", []))
        self.assertEqual(got.areas, [self.old.areas[0], new.areas[1]])
        for part in ("purpose", "entries", "settings", "excluded"):
            self.assertEqual(getattr(got, part), getattr(self.old, part))
        self.assertEqual(dataclasses.asdict(self.old), before)

    def test_a_new_row_keeps_its_place(self):
        jobs = area("jobs", "app/jobs/**")
        new = dataclasses.replace(self.old, areas=[self.old.areas[0], jobs, self.old.areas[1]])
        self.assertEqual(health_map.merge_update(self.old, new, {"app/jobs/**"}).areas, new.areas)
        self.assertEqual(health_map.merge_update(self.old, new, set()).areas, self.old.areas)
        first = dataclasses.replace(self.old, areas=[jobs] + self.old.areas)
        self.assertEqual(health_map.merge_update(self.old, first, {"jobs"}).areas, first.areas)

    def test_a_touched_row_can_move_to_another_table(self):
        moved = {"paths": ["docs/**"], "what": "x"}
        new = dataclasses.replace(self.old, excluded=[], settings=self.old.settings + [moved])
        got = health_map.merge_update(self.old, new, {"docs/**"})
        self.assertEqual((got.settings, got.excluded), (new.settings, []))

    def test_a_row_is_touched_by_its_whole_path_cell(self):
        self.old.settings[0]["paths"] = ["a.toml", "b.toml"]
        new = dataclasses.replace(self.old, settings=[{"paths": ["a.toml", "b.toml"], "what": "new"}])
        self.assertEqual(health_map.merge_update(self.old, new, {"a.toml, b.toml"}).settings, new.settings)


if __name__ == "__main__":
    unittest.main()
