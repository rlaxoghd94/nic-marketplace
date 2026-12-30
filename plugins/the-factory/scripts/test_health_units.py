"""Tests for health_units.py.

    python3 -m unittest discover -s scripts -p 'test_health_units.py' -v
"""
import os
import tempfile
import time
import unittest

import health_units
from health_map import Map


def area(name, paths, role):
    return {"name": name, "paths": [paths], "role": role, "needs": [], "note": ""}


def one_area(name, paths, role):
    return Map(areas=[area(name, paths, role)])


def folders(*rows):
    """A map with an area for each (name, role), its files in the folder of that name."""
    return Map(areas=[area(name, name + "/**", role) for name, role in rows])


def units(mapping):
    """The files of each unit."""
    out = {}
    for path in sorted(mapping):
        out.setdefault(mapping[path], []).append(path)
    return out


m = one_area("core", "app/**", "core")
sizes = {"app/%s/%d.py" % (folder, i): 60_000 for folder in "ab" for i in range(2)}


class FirstSplitTests(unittest.TestCase):
    def test_big_area_is_split_by_folder(self):
        sizes = {"app/a/%d.py" % i: 60_000 for i in range(2)} | {"app/b/%d.py" % i: 60_000 for i in range(2)}
        got = health_units.split(one_area("core", "app/**", "core"), sizes, {})
        self.assertEqual(sorted(set(got.values())), ["core", "core-2"])
        self.assertEqual({got["app/a/0.py"], got["app/a/1.py"]}, {"core"})

    def test_area_that_fits_is_one_unit(self):
        got = health_units.split(m, {"app/a/x.py": health_units.UNIT_BYTES - 1, "app/b/y.py": 1}, {})
        self.assertEqual(set(got.values()), {"core"})

    def test_big_folder_is_split_one_level_down(self):
        got = health_units.split(m, {"app/a/x/1.py": 90_000, "app/a/y/1.py": 50_000, "app/a/y/2.py": 50_000,
                                     "app/b/1.py": 90_000}, {})
        self.assertEqual(units(got), {"core": ["app/a/x/1.py"], "core-2": ["app/a/y/1.py", "app/a/y/2.py"],
                                      "core-3": ["app/b/1.py"]})

    def test_big_flat_folder_is_cut_in_name_order(self):
        got = health_units.split(m, {"app/%d.py" % i: 60_000 for i in range(5)}, {})
        self.assertEqual(units(got), {"core": ["app/0.py", "app/1.py"], "core-2": ["app/2.py", "app/3.py"],
                                      "core-3": ["app/4.py"]})

    def test_small_folders_share_a_unit(self):
        got = health_units.split(m, {"app/%02d/x.py" % i: 10_000 for i in range(20)}, {})
        self.assertEqual([len(files) for files in units(got).values()], [15, 5])

    def test_small_neighbours_are_merged_under_the_first_name(self):
        got = health_units.split(folders(("one", "core"), ("two", "core")), {"one/a.py": 10, "two/a.py": 10}, {})
        self.assertEqual(units(got), {"one": ["one/a.py", "two/a.py"]})

    def test_areas_that_are_not_merged(self):
        limit = health_units.UNIT_BYTES
        for name, rows, sizes in (
                ("another role", (("one", "core"), ("two", "entry")), {"one/a.py": 10, "two/a.py": 10}),
                ("not neighbours", (("one", "core"), ("mid", "entry"), ("two", "core")),
                 {"one/a.py": 10, "mid/a.py": 10, "two/a.py": 10}),
                ("a test area between", (("one", "core"), ("mid", "test"), ("two", "core")),
                 {"one/a.py": 10, "mid/a.py": 10, "two/a.py": 10}),
                ("too big together", (("one", "core"), ("two", "core")), {"one/a.py": 10, "two/a.py": limit - 9}),
                ("neither is small", (("one", "core"), ("two", "core")),
                 {"one/a.py": limit // 4, "two/a.py": limit // 4})):
            with self.subTest(name):
                got = health_units.split(folders(*rows), sizes, {})
                self.assertNotEqual(got["one/a.py"], got["two/a.py"])

    def test_tests_and_excluded_files_have_no_unit(self):
        mixed = folders(("app", "core"), ("tests", "test"))
        mixed.excluded.append({"paths": ["docs/**"], "why": "generated"})
        got = health_units.split(mixed, {"app/a.py": 1, "tests/a.py": 1, "docs/a.md": 1}, {})
        self.assertEqual(got, {"app/a.py": "app"})

    def test_settings_are_one_unit_whatever_their_size(self):
        mixed = folders(("settings", "core"))
        mixed.settings.append({"paths": ["*.toml", "ci/**"], "what": "build"})
        sizes = {"a.toml": 400_000, "ci/x.yml": 400_000, "settings/a.py": 1}
        got = health_units.split(mixed, sizes, {})
        self.assertEqual(got, {"a.toml": "settings", "ci/x.yml": "settings", "settings/a.py": "settings-2"})
        self.assertEqual(health_units.split(mixed, sizes, got), got)

    def test_file_over_the_limit_is_alone(self):
        got = health_units.split(m, {"app/a.py": 10, "app/b.py": 200 * 1024, "app/c.py": 10}, {})
        self.assertEqual(units(got), {"core": ["app/a.py", "app/c.py"], "core-2": ["app/b.py"]})

    def test_file_over_the_limit_does_not_part_the_small_ones(self):
        small = {"app/%s/%d.py" % (folder, i): 30 for folder in "az" for i in range(4)}
        for big in ("app/m.py", "app/m/x.py", "app/a/2big.py"):
            with self.subTest(big):
                got = health_units.split(m, small | {big: 200 * 1024}, {})
                self.assertEqual(units(got), {"core": sorted(small), "core-2": [big]})
        got = health_units.split(m, {"app/a.py": 200 * 1024, "app/b.py": 200 * 1024}, {})
        self.assertEqual(units(got), {"core": ["app/a.py"], "core-2": ["app/b.py"]})

    def test_names_are_safe_and_unique(self):
        rows = Map(areas=[area("Web UI / Pages", "a/**", "entry"), area("web-ui-pages", "b/**", "core"),
                          area("주문", "c/**", "adapter")])
        got = health_units.split(rows, {"a/x": 1, "b/x": 1, "c/x": 1}, {})
        self.assertEqual(got, {"a/x": "web-ui-pages", "b/x": "web-ui-pages-2", "c/x": "area"})

    def test_order_of_the_input_does_not_matter(self):
        rows = folders(("one", "core"), ("two", "core"), ("big", "entry"))
        sizes = {"one/a": 5, "two/a": 5} | {"big/%d/%d" % (i, j): 50_000 for i in range(4) for j in range(3)}
        first = health_units.split(rows, sizes, {})
        self.assertEqual(health_units.split(rows, dict(reversed(sizes.items())), {}), first)
        grown = sizes | {"big/0/new%d" % i: 90_000 for i in range(4)} | {"big/9/x": 5, "two/b": 5}
        again = health_units.split(rows, grown, first)
        self.assertEqual(health_units.split(rows, dict(reversed(grown.items())), dict(reversed(first.items()))), again)
        self.assertEqual(health_units.split(rows, grown, again), again)


class NextSplitTests(unittest.TestCase):
    def setUp(self):
        self.first = health_units.split(m, sizes, {})

    def test_mapping_is_kept_and_new_file_joins_its_folder(self):
        first = health_units.split(m, sizes, {})
        again = health_units.split(m, sizes | {"app/a/new.py": 10}, first)
        self.assertEqual({k: again[k] for k in first}, first)
        self.assertEqual(again["app/a/new.py"], first["app/a/0.py"])
        self.assertEqual(health_units.regrouped(first, again), set())

    def test_only_the_doubled_unit_is_resplit(self):
        first = self.first
        grown = sizes | {"app/a/big%d.py" % i: 100_000 for i in range(3)}
        again = health_units.split(m, grown, first)
        self.assertEqual(health_units.regrouped(first, again), {"core"})
        self.assertEqual({again["app/b/0.py"], again["app/b/1.py"]}, {"core-2"})
        self.assertEqual(sorted(set(again.values())), ["core", "core-2", "core-3", "core-4", "core-5"])

    def test_resplit_of_a_numbered_unit_names_that_unit(self):
        grown = sizes | {"app/c/%d.py" % i: 100_000 for i in range(3)}
        again = health_units.split(m, grown, self.first)
        self.assertEqual(health_units.regrouped(self.first, again), {"core-2"})
        self.assertEqual({again[path] for path in sizes}, {"core", "core-2"})

    def test_unit_up_to_twice_the_limit_is_kept(self):
        room = health_units.UNIT_BYTES * 2 - 120_000
        kept = sizes | {"app/a/x.py": room // 2, "app/a/y.py": room // 2}
        self.assertEqual(set(health_units.split(m, kept, self.first).values()), {"core", "core-2"})

    def test_new_file_of_a_new_folder_joins_the_last_unit_of_its_area(self):
        again = health_units.split(m, sizes | {"app/c/new.py": 10}, self.first)
        self.assertEqual(again["app/c/new.py"], "core-2")

    def test_new_file_does_not_join_the_unit_of_another_area(self):
        rows = Map(areas=[area("page", "app/*.html", "entry"), area("core", "**", "core")])
        first = health_units.split(rows, {"app/a.html": 1, "app/b.html": 1, "lib/a.py": 1}, {})
        again = health_units.split(rows, {"app/a.html": 1, "app/b.html": 1, "lib/a.py": 1, "app/x.py": 1}, first)
        self.assertEqual(again["app/x.py"], "core")

    def test_file_over_the_limit_stays_alone(self):
        first = {"app/a.py": "core"}
        again = health_units.split(m, {"app/a.py": 10, "app/big.py": 200_000}, first)
        self.assertEqual(units(again), {"core": ["app/a.py"], "core-new1": ["app/big.py"]})
        third = health_units.split(m, {"app/a.py": 10, "app/big.py": 400_000, "app/c.py": 10}, again)
        self.assertEqual(units(third), {"core": ["app/a.py", "app/c.py"], "core-new1": ["app/big.py"]})
        self.assertEqual(health_units.regrouped(again, third), set())

    def test_new_file_over_the_limit_moves_no_other_file(self):
        old = {"app/m%d" % i: 1024 for i in range(4)}
        first = health_units.split(m, old, {})
        for name in ("app/a_big", "app/m1_big"):
            with self.subTest(name):
                again = health_units.split(m, old | {name: 200 * 1024}, first)
                self.assertEqual(again, first | {name: "core-new1"})
                self.assertEqual(health_units.regrouped(first, again), set())

    def test_file_that_grew_over_the_limit_moves_out_alone(self):
        old = {"app/m%d" % i: 1024 for i in range(4)}
        first = health_units.split(m, old, {})
        for size in (200 * 1024, 400 * 1024):
            with self.subTest(size):
                again = health_units.split(m, old | {"app/m1": size}, first)
                self.assertEqual(again, first | {"app/m1": "core-new1"})
                self.assertEqual(health_units.regrouped(first, again), set())

    def test_one_of_several_grown_files_keeps_the_unit(self):
        first = {"app/a": "core", "app/b": "core"}
        again = health_units.split(m, {"app/a": 200_000, "app/b": 200_000}, first)
        self.assertEqual(again, {"app/a": "core", "app/b": "core-new1"})

    def test_small_file_does_not_join_a_file_over_the_limit(self):
        first = {"app/big": "core"}
        again = health_units.split(m, {"app/big": 200_000, "app/a": 10}, first)
        self.assertEqual(again, {"app/big": "core", "app/a": "core-new1"})
        self.assertEqual(health_units.regrouped(first, again), set())

    def test_moved_file_does_not_pull_new_files_into_its_unit(self):
        rows = Map(areas=[area("two", "b/**", "entry"), area("zed", "a/**", "core")])
        rows.areas[0]["paths"] += ["a/0", "c/**"]
        first = {"a/%d" % i: "zed" for i in range(9)} | {"b/1": "two"}
        new = {"c/new": 10, "c/n2": 10, "a/00": 10}
        rows.areas[0]["paths"].append("a/00")
        again = health_units.split(rows, dict.fromkeys(first, 10) | new, first)
        self.assertEqual(again, first | dict.fromkeys(new, "two"))
        del first["b/1"]  # now the area has no unit of its own
        again = health_units.split(rows, dict.fromkeys(first, 10) | new, first)
        self.assertEqual(again, first | dict.fromkeys(new, "two"))

    def test_new_file_of_a_merged_area_joins_the_shared_unit(self):
        rows = folders(("one", "core"), ("two", "core"))
        old = {"one/a": 10, "one/b": 10, "two/a": 10}
        first = health_units.split(rows, old, {})
        again = health_units.split(rows, old | {"two/b": 10, "two/x/c": 10}, first)
        self.assertEqual(set(again.values()), {"one"})

    def test_new_area_with_a_numbered_name_is_not_a_split(self):
        rows = folders(("api", "core"), ("api-2", "core"))
        first = {"api/a": "api"}
        again = health_units.split(rows, {"api/a": 10, "api-2/a": 10}, first)
        self.assertEqual(again["api/a"], "api")
        self.assertEqual(health_units.regrouped(first, again), set())

    def test_files_that_left_the_areas_leave_their_unit(self):
        rows = one_area("core", "app/**", "core")
        rows.areas.insert(0, area("tests", "app/a/0.py", "test"))
        rows.areas.insert(0, area("rest", "none", "core"))
        now = {path: size for path, size in sizes.items() if path != "app/b/0.py"}
        self.assertEqual(health_units.split(rows, now, self.first), {"app/a/1.py": "core", "app/b/1.py": "core-2"})

    def test_new_area_gets_its_own_unit(self):
        rows = Map(areas=m.areas + [area("extra", "extra/**", "core")])
        again = health_units.split(rows, sizes | {"extra/a.py": 10}, self.first)
        self.assertEqual(again, self.first | {"extra/a.py": "extra"})
        self.assertEqual(health_units.regrouped(self.first, again), set())

    def test_name_of_a_unit_that_is_gone_is_not_given_to_other_files(self):
        again = health_units.split(m, {"app/new/a.py": 1}, self.first)
        self.assertEqual(again, {"app/new/a.py": "core-new1"})
        self.assertEqual(health_units.regrouped(self.first, again), set())


class RoleTests(unittest.TestCase):
    def test_roles(self):
        rows = folders(("one", "entry"), ("two", "support"))
        rows.settings.append({"paths": ["*.toml"], "what": "build"})
        mapping = health_units.split(rows, {"one/a": 1, "two/a": 1, "x.toml": 1}, {})
        self.assertEqual(health_units.unit_roles(rows, mapping),
                         {"one": "entry", "two": "support", "settings": "settings"})

    def test_unit_with_files_of_two_roles_has_that_of_most_files(self):
        rows = folders(("one", "support"), ("two", "entry"))
        self.assertEqual(health_units.unit_roles(rows, {"one/a": "u", "one/b": "u", "two/a": "u"}), {"u": "support"})
        self.assertEqual(health_units.unit_roles(rows, {"one/a": "u", "two/a": "u"}), {"u": "entry"})


class EdgeTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.repo = folder.name
        self.paths = []

    def write(self, files):
        for path, text in files.items():
            full = os.path.join(self.repo, path)
            os.makedirs(os.path.dirname(full), exist_ok=True)
            with open(full, "wb") as f:
                f.write(text if isinstance(text, bytes) else text.encode())
            self.paths.append(path)

    def files(self):
        return self.paths

    def edges(self, files):
        """(src, dst, line) of the imports between `files`, the only ones of the repository."""
        self.paths = []
        self.write(files)
        return [(e["src"], e["dst"], e["line"]) for e in health_units.file_edges(self.repo, self.files())]

    def test_imports_of_huge_and_minified_files_are_not_read(self):
        """A regular expression takes minutes on some of them."""
        line = 'import b from "./b"\n'
        self.write({"b.js": "", "ok.js": line, "long.js": line + 'x = "' + '\\\\"' * 100_000,
                    "comments.js": line + "/* " * 1000,
                    "big.js": line + "x = 1\n" * 100_000, "big.py": "import ok\n" + "x = 1\n" * 100_000, "ok.py": "",
                    "big.txt": "x" * 600_000})
        started = time.monotonic()
        got = [(e["src"], e["line"]) for e in health_units.file_edges(self.repo, self.files())]
        self.assertEqual(got, [("comments.js", 1), ("ok.js", 1)])
        self.assertEqual(sorted(health_units.without_import_reading(self.repo, self.files())),
                         ["big.js", "big.py", "long.js"])
        self.assertLess(time.monotonic() - started, 5)

    def test_many_unclosed_comments_take_no_time(self):
        self.write({"a.js": ("/* " * 1000 + "\n") * 150})
        started = time.monotonic()
        self.assertEqual(health_units.file_edges(self.repo, self.files()), [])
        self.assertLess(time.monotonic() - started, 5)

    def test_line_of_an_import(self):
        self.write({"b.ts": "", "a.ts": "\n" * 3000 + "".join('import {\n  x\n} from "./b"\n' for _ in range(2))})
        got = [e["line"] for e in health_units.file_edges(self.repo, self.files())]
        self.assertEqual(got, [3003, 3006])

    def test_python_relative_and_absolute(self):
        self.write({"app/__init__.py": "", "app/a.py": "from . import b\nimport lib.x\n", "app/b.py": "",
                    "lib/x.py": ""})
        got = {(e["src"], e["dst"], e["line"]) for e in health_units.file_edges(self.repo, self.files())}
        self.assertEqual(got, {("app/a.py", "app/b.py", 1), ("app/a.py", "lib/x.py", 2)})

    def test_python_names_of_a_module_and_a_package(self):
        got = self.edges({"app/__init__.py": "", "app/sub/__init__.py": "", "app/sub/c.py": "",
                          "app/a.py": "from app.sub import name, c\nfrom .sub.c import other\nfrom app import *\n",
                          "app/sub/d.py": "from .. import a\nfrom ..... import a\n"})
        self.assertEqual(got, [("app/a.py", "app/sub/__init__.py", 1), ("app/a.py", "app/sub/c.py", 1),
                               ("app/a.py", "app/sub/c.py", 2), ("app/a.py", "app/__init__.py", 3),
                               ("app/sub/d.py", "app/a.py", 1)])

    def test_python_top_folder_without_init_is_a_root(self):
        self.assertEqual(self.edges({"src/app/a.py": "import app.b\n", "src/app/b.py": ""}),
                         [("src/app/a.py", "src/app/b.py", 1)])
        self.assertEqual(self.edges({"pkg/__init__.py": "", "pkg/b.py": "", "main.py": "import b\n"}), [])

    def test_python_own_folder_comes_before_the_others(self):
        got = self.edges({"one/util.py": "", "two/util.py": "", "two/a.py": "import util\n"})
        self.assertEqual(got, [("two/a.py", "two/util.py", 1)])

    def test_python_script_imports_a_file_beside_it(self):
        got = self.edges({"a/b/c/run.py": "import base\nfrom lib import x\nimport json\n", "a/b/c/base.py": "",
                          "a/b/c/lib/x.py": ""})
        self.assertEqual(got, [("a/b/c/run.py", "a/b/c/base.py", 1), ("a/b/c/run.py", "a/b/c/lib/x.py", 2)])

    def test_python_root_comes_before_the_folder_of_the_file(self):
        for root in ("base.py", "src/base.py"):
            with self.subTest(root=root):
                got = self.edges({"a/b/c/run.py": "import base\nfrom base import x\n", "a/b/c/base.py": "",
                                  "a/b/c/base/x.py": "", root: ""})
                self.assertEqual(got, [("a/b/c/run.py", root, 1), ("a/b/c/run.py", root, 2)])

    def test_python_file_beside_a_script_hides_the_standard_library(self):
        self.assertEqual(self.edges({"a/b/run.py": "import os\n", "a/b/os.py": "import os\n"}),
                         [("a/b/run.py", "a/b/os.py", 1)])

    def test_files_that_cannot_be_read_have_no_imports(self):
        self.write({"b.py": "", "broken.py": "import b\ndef (\n", "nul.py": "import b\n\0",
                    "latin.py": b"import b  # \xe9\n", "x.js": b'import "./y"; // \xe9\n', "y.js": ""})
        self.assertEqual(health_units.file_edges(self.repo, self.files() + ["gone.py", "gone.kt"]), [])

    def test_kotlin_import_by_package(self):
        self.write({"src/main/kotlin/a/Svc.kt": "package shop.a\nimport shop.b.Repo\nclass Svc\n",
                    "src/main/kotlin/b/Repo.kt": "package shop.b\nclass Repo\n"})
        got = [(e["src"], e["dst"]) for e in health_units.file_edges(self.repo, self.files())]
        self.assertEqual(got, [("src/main/kotlin/a/Svc.kt", "src/main/kotlin/b/Repo.kt")])

    def test_kotlin_declarations(self):
        for name, declaration in (
                ("Kind", "internal enum class Kind { A }"), ("Port", "fun interface Port {"),
                ("One", "@Serializable data object One"), ("Id", '@JvmInline @Named("a") value class Id(val v: Int)'),
                ("slug", "fun String?.slug() = 1"), ("first", "inline fun <reified T> Map<String, List<T>>.first(): T"),
                ("LIMIT", "const val LIMIT = 1"), ("lazyOne", "val lazyOne by a.b"),
                ("size2", "val List<Int>.size2: Int"),
                ("Names", "typealias Names = List<String>"), ("Kind.A", "enum class Kind { A }"),
                ("Kind as K", "enum class Kind { A }")):
            with self.subTest(declaration=declaration):
                got = self.edges({"a.kt": "package a\nimport b.%s\n" % name,
                                  "b.kt": "package b\n%s\n" % declaration})
                self.assertEqual(got, [("a.kt", "b.kt", 2)])

    def test_what_is_not_a_declaration_of_the_package(self):
        got = self.edges({"a.kt": "package a\nimport b.inner\nimport b.Old\nimport b.c.D\n// import b.Real\n",
                          "b.kt": "package b\nclass Real {\n    fun inner() = 1\n}\n/*\nclass Old\n*/\n",
                          "build.gradle.kts": "val b = 1\n"})
        self.assertEqual(got, [])

    def test_java_imports(self):
        got = self.edges({
            "A.java": "package a;\nimport b.*;\nimport static b.B.make;\nimport b.E;\nimport java.util.List;\n",
            "B.java": "package b;\npublic final class B<T> {\n}\n", "E.java": "package b;\npublic enum E { X }\n",
            "Sub.java": "package b.sub;\nclass Sub {}\n"})
        self.assertEqual(got, [("A.java", "B.java", 2), ("A.java", "E.java", 2), ("A.java", "B.java", 3),
                               ("A.java", "E.java", 4)])

    def test_javascript_relative_paths(self):
        got = self.edges({
            "web/a.js": 'const x = require("./x")\nimport d from "./dir"\nimport React from "react"\n'
                        "export * from '../lib/y.js'\nimport './x'\nconst l = import(/* lazy */ './x')\n"
                        'import {\n  p,\n} from "./dir/"\nimport z from "../../out"\n',
            "web/x.jsx": "", "web/dir/index.ts": "", "lib/y.ts": ""})
        self.assertEqual(got, [("web/a.js", "web/x.jsx", 1), ("web/a.js", "web/dir/index.ts", 2),
                               ("web/a.js", "lib/y.ts", 4), ("web/a.js", "web/x.jsx", 5), ("web/a.js", "web/x.jsx", 6),
                               ("web/a.js", "web/dir/index.ts", 9)])

    def test_javascript_comments_are_not_imports(self):
        got = self.edges({"a.ts": '// import "./b"\n/*\nimport "./b"\n*/\nconst u = "http://x"; import "./b"\n',
                          "b.ts": ""})
        self.assertEqual(got, [("a.ts", "b.ts", 5)])

    def test_code_is_the_text_of_the_line(self):
        self.write({"a.py": "def f():\r\n    import b  # late\r\n", "b.py": "",
                    "a.js": '  import b from "./b" // why\n', "b.js": ""})
        self.assertEqual(health_units.file_edges(self.repo, self.files()), [
            {"src": "a.js", "dst": "b.js", "line": 1, "code": 'import b from "./b" // why'},
            {"src": "a.py", "dst": "b.py", "line": 2, "code": "import b  # late"}])

    def test_readable(self):
        for path in ("a.py", "a.kt", "a.kts", "A.java", "a.js", "a.jsx", "a.mjs", "a.cjs", "a.ts", "a.tsx", "a.mts"):
            self.assertTrue(health_units.readable(path), path)
        for path in ("a.go", "a.json", "py", "Makefile"):
            self.assertFalse(health_units.readable(path), path)


def edge(src, dst):
    return {"src": src, "dst": dst, "line": 1, "code": ""}


class UnitEdgeTests(unittest.TestCase):
    def test_edges_between_units(self):
        mapping = {"one/a.py": "one", "one/b.py": "one", "two/a.py": "two", "x.toml": "settings"}
        rows = folders(("one", "core"), ("two", "core"))
        rows.settings.append({"paths": ["*.toml"], "what": "build"})
        got = health_units.unit_edges(rows, mapping, [
            edge("one/a.py", "one/b.py"), edge("one/a.py", "two/a.py"), edge("tests/a.py", "one/a.py"),
            edge("two/a.py", "tests/a.py"), edge("x.toml", "one/a.py")])
        self.assertEqual(got, {"one": {"two", "settings"}, "two": {"settings"}, "settings": set()})

    def test_needs_of_the_map_count_where_no_import_can_be_read(self):
        rows = folders(("go", "core"), ("lib", "core"), ("mixed", "entry"))
        for row in rows.areas:
            row["needs"] = ["go", "lib", "gone"]
        mapping = {"go/a.go": "go", "go/b.go": "go-2", "lib/a.go": "lib", "lib/b.go": "lib-2", "mixed/a.go": "mixed",
                   "mixed/a.py": "mixed"}
        self.assertEqual(health_units.unit_edges(rows, mapping, []), {
            "go": {"go-2", "lib", "lib-2"}, "go-2": {"go", "lib", "lib-2"},
            "lib": {"go", "go-2", "lib-2"}, "lib-2": {"go", "go-2", "lib"}, "mixed": set()})


class OrderTests(unittest.TestCase):
    def test_ring_shares_a_level(self):
        needs = {"a": {"b"}, "b": {"a"}, "c": {"a"}, "settings": set()}
        self.assertEqual(health_units.levels(needs), {"settings": 0, "a": 0, "b": 0, "c": 1})
        self.assertEqual(health_units.rings(needs), [{"a", "b"}])

    def test_settings_raise_no_level(self):
        needs = {"a": {"settings"}, "b": {"a", "settings"}, "settings": set()}
        self.assertEqual(health_units.levels(needs), {"settings": 0, "a": 0, "b": 1})
        self.assertEqual(health_units.rings(needs), [])

    def test_level_is_the_longest_way_down(self):
        needs = {"top": {"low", "x"}, "x": {"y"}, "y": {"x", "z"}, "z": {"y", "low"}, "low": set()}
        self.assertEqual(health_units.levels(needs), {"low": 0, "x": 1, "y": 1, "z": 1, "top": 2})

    def test_rings_are_in_order_of_their_smallest_member(self):
        needs = {"d": {"c"}, "c": {"d", "z"}, "z": {"a"}, "a": {"z"}, "alone": {"a"}}
        self.assertEqual(health_units.rings(needs), [{"a", "z"}, {"c", "d"}])

    def test_long_chain(self):
        needs = {str(i): {str(i + 1)} for i in range(5000)} | {"5000": set()}
        self.assertEqual(health_units.levels(needs)["0"], 5000)


if __name__ == "__main__":
    unittest.main()
