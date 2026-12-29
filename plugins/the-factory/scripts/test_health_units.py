"""Tests for health_units.py.

    python3 -m unittest discover -s scripts -p 'test_health_units.py' -v
"""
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
        self.assertEqual(units(got), {"core": ["app/a.py"], "core-2": ["app/b.py"], "core-3": ["app/c.py"]})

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


if __name__ == "__main__":
    unittest.main()
