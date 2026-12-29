"""Tests for health_checks.py. They write files to a scratch folder and compute the items.

    python3 -m unittest discover -s scripts -p 'test_health_checks.py' -v
"""
import ast
import json
import os
import random
import sys
import tempfile
import unittest

import health
import health_checks
import health_map


def fn(name, lines=0, ifs=0):
    """A function with `ifs` branches, filled up to `lines` lines."""
    body = ["def %s(x):" % name] + ["    if x: pass"] * ifs + ["    return x"]
    body[1:1] = ["    x = 1"] * (lines - len(body))
    return "\n".join(body) + "\n"


def edge(src, dst, line):
    return {"src": src, "dst": dst, "line": line, "code": "import %s" % dst}


def area_map(*names):
    rows = [{"name": name, "paths": [name + "/**"], "role": "core", "needs": [], "note": ""} for name in names]
    return health_map.Map(areas=rows)


def branches(source):
    return health_checks.branches(ast.parse(source))


class Case(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.repo = os.path.realpath(folder.name)

    def write(self, files):
        for path, text in files.items():
            full = os.path.join(self.repo, path)
            os.makedirs(os.path.dirname(full), exist_ok=True)
            with open(full, "w", encoding="utf-8") as f:
                f.write(text)

    def survives_the_ledger(self, items):
        """The items come back from the ledger as they went in."""
        full = [dict(i, id="H%d" % n, since="2026-12-29", checks=1) for n, i in enumerate(items, 1)]
        for lang in ("en", "ko"):
            text = health.render_section(self.repo, "api", health.Section(open=full), lang)
            self.assertEqual(health.parse_section(text.splitlines(keepends=True)).open, full)


class Lint(Case):
    def items(self, hits, commands=("ruff check .",), **more):
        return health_checks.lint_items(self.repo, {"hits": hits, "commands": list(commands), "tail": ""}, **more)

    def test_one_item_per_rule_with_three_places(self):
        self.write({"a.py": "import os\n    import re\n"})
        hits = [health.lint_hit("a.py", n, "F401", "unused") for n in range(1, 6)]
        hits.append(health.lint_hit("a.py", 9, "E711", "x"))
        items, more = self.items(hits)
        self.assertEqual([(i["function"], i["evidence_total"], len(i["evidence"]), i["rerun"]) for i in items],
                         [("E711", 1, 1, "ruff check ."), ("F401", 5, 3, "ruff check .")])
        self.assertEqual(more, 0)
        self.assertEqual({(i["severity"], i["kind"], i["source"], i["path"]) for i in items},
                         {("P2", "maintenance", "lint", "-")})
        self.assertEqual(items[1]["title"], "F401 · 5 places")
        self.assertEqual(items[1]["evidence"][1], {"path": "a.py", "line": 2, "code": "import re", "note": "unused"})
        self.assertEqual(items[1]["evidence"][2]["code"], "")  # the file has no third line
        self.survives_the_ledger(items)

    def test_the_ten_rules_with_the_most_violations(self):
        hits = [health.lint_hit("a.py", n, "E%03d" % rule, "x") for rule in range(1, 13) for n in range(1, rule + 1)]
        items, more = self.items(hits)
        self.assertEqual([i["function"] for i in items], ["E%03d" % rule for rule in range(3, 13)])
        self.assertEqual(more, 2)

    def test_equal_counts_are_cut_by_name(self):
        hits = [health.lint_hit("a.py", 1, "E%03d" % rule, "x") for rule in range(12, 0, -1)]
        self.assertEqual([i["function"] for i in self.items(hits)[0]], ["E%03d" % rule for rule in range(1, 11)])

    def test_output_without_places_makes_no_item(self):
        lint = {"hits": [], "commands": ["make lint"], "tail": "lint failed", "ok": False}
        self.assertEqual(health_checks.lint_items(self.repo, lint), ([], 0))

    def test_violations_without_a_rule_are_one_item(self):
        (one,), _ = self.items([health.lint_hit("a.py", 1, "-", "odd"), health.lint_hit("b.py", 0, "-", "odder")])
        self.assertEqual((one["function"], one["evidence_total"]), ("-", 2))
        self.assertEqual(one["evidence"][1]["line"], 1)  # the ledger has no line 0
        self.survives_the_ledger([one])

    def test_code_of_a_long_line_is_cut(self):
        self.write({"a.js": "x" * 200 + "\n" + "y" * 201 + "\n"})
        (one,), _ = self.items([health.lint_hit("a.js", n, "semi", "m") for n in (1, 2)])
        self.assertEqual([place["code"] for place in one["evidence"]], ["x" * 200, "y" * 199 + "…"])

    def test_rerun_is_the_command_that_found_it(self):
        hits = [dict(health.lint_hit("a.py", 1, rule, "m"), command=command)
                for rule, command in (("F1", "ruff"), ("semi", "eslint"), ("-", "ruff"), ("-", "eslint"))]
        items, _ = self.items(hits, commands=("ruff", "eslint"))
        self.assertEqual({i["function"]: i["rerun"] for i in items}, {"F1": "ruff", "semi": "eslint", "-": "ruff"})

    def test_rules_the_ledger_knows_are_kept_over_the_limit(self):
        hits = [health.lint_hit("a.py", 1, "E%03d" % rule, "x") for rule in range(1, 13)]
        items, more = self.items(hits, keep={"E012", "gone"})
        self.assertEqual([i["function"] for i in items], ["E%03d" % rule for rule in (*range(1, 11), 12)])
        self.assertEqual(more, 1)

    def test_order_of_the_hits_does_not_matter(self):
        hits = [health.lint_hit(path, n, rule, "x")
                for path in ("b.py", "a.py") for n in (10, 9) for rule in ("E1", "F1")]
        first = json.dumps(self.items(hits))
        self.assertEqual(json.dumps(self.items(hits[::-1])), first)
        self.assertEqual([(p["path"], p["line"]) for p in self.items(hits)[0][0]["evidence"]],
                         [("a.py", 9), ("a.py", 10), ("b.py", 9)])


class Cycles(Case):
    def items(self, names, edges, **more):
        m = area_map(*names)
        paths = sorted({e[end] for e in edges for end in ("src", "dst")})
        return health_checks.cycle_items(m, health_map.assign(m, paths), edges, **more)

    def test_two_areas_in_a_ring(self):
        edges = [edge("billing/i.py", "orders/m.py", 4), edge("orders/s.py", "billing/t.py", 9),
                 edge("billing/i.py", "billing/t.py", 5), edge("billing/i.py", "orders/z.py", 8)]
        (one,) = self.items(["orders", "billing"], edges)
        self.assertEqual((one["function"], len(one["evidence"])), ("billing <-> orders", 2))
        self.assertEqual((one["severity"], one["kind"], one["source"], one["path"], one["rerun"], one["title"]),
                         ("P2", "maintenance", "cycle", "-", "", "billing and orders import each other"))
        self.assertEqual(one["evidence"], [
            {"path": "billing/i.py", "line": 4, "code": "import orders/m.py", "note": "billing imports orders"},
            {"path": "orders/s.py", "line": 9, "code": "import billing/t.py", "note": "orders imports billing"}])
        self.survives_the_ledger([one])

    def test_three_areas_in_a_ring_are_one_item(self):
        edges = [edge("a/x.py", "b/x.py", 1), edge("b/x.py", "c/x.py", 1), edge("c/x.py", "a/x.py", 1),
                 edge("d/x.py", "a/x.py", 1), edge("c/x.py", "e/x.py", 1)]
        (one,) = self.items("abcde", edges)
        self.assertEqual((one["function"], one["title"], one["evidence_total"]),
                         ("a <-> b <-> c", "3 areas import each other in a ring", 3))

    def test_no_item_without_a_ring_of_areas(self):
        inside = [edge("a/x.py", "a/y.py", 1), edge("a/y.py", "a/x.py", 1)]
        self.assertEqual(self.items("ab", inside + [edge("a/x.py", "b/x.py", 2)]), [])

    def test_files_outside_the_areas_do_not_count(self):
        self.assertEqual(self.items("a", [edge("a/x.py", "setup.py", 1), edge("setup.py", "a/x.py", 1)]), [])

    def test_an_area_may_have_any_name(self):
        (one,) = self.items(["settings", "a"], [edge("a/x.py", "settings/x.py", 1), edge("settings/x.py", "a/x.py", 1)])
        self.assertEqual(one["function"], "a <-> settings")

    def test_six_directions_and_separate_rings(self):
        edges = [edge(a + "/x.py", b + "/x.py", 1) for a in "abc" for b in "abc" if a != b]
        self.assertEqual([len(i["evidence"]) for i in self.items("abc", edges)], [6])
        edges += [edge(a + "/x.py", b + "/x.py", 1) for a, b in ("ad", "da", "ef", "fe")]
        ring, other = self.items("abcdef", edges)
        self.assertEqual((len(ring["evidence"]), ring["evidence_total"], other["function"]), (6, 8, "e <-> f"))
        self.survives_the_ledger([ring, other])

    def test_order_of_the_edges_does_not_matter(self):
        edges = [edge("%s/%d.py" % (a, n), b + "/x.py", n) for a, b in ("ab", "bc", "ca") for n in (2, 10, 1)]
        first = json.dumps(self.items("abc", edges))
        random.Random(1).shuffle(edges)
        self.assertEqual(json.dumps(self.items("abc", edges)), first)


class LongFunctions(Case):
    def items(self, text, churn=None, **more):
        self.write({"a.py": text})
        return health_checks.long_function_items(self.repo, ["a.py"], churn or {}, **more)[0]

    def test_length_and_branch_limits(self):
        items = self.items(fn("ok", lines=80) + fn("long", lines=81) + fn("branchy", ifs=16) + fn("fine", ifs=15))
        self.assertEqual([i["function"] for i in items], ["branchy", "long"])
        self.assertEqual(items[1], {
            "severity": "P2", "title": "`long()` is 81 lines with 0 branches", "path": "a.py", "function": "long",
            "kind": "maintenance", "source": "complexity", "problem": items[1]["problem"], "fix": items[1]["fix"],
            "evidence": [{"path": "a.py", "line": 81, "code": "def long(x):", "note": "lines 81-161"}],
            "evidence_total": 1, "rerun": ""})
        self.survives_the_ledger(items)

    def test_nested_functions_and_methods(self):
        inner = "".join("    " + line + "\n" for line in fn("inner", lines=81).splitlines())
        self.assertEqual([i["function"] for i in self.items("def outer():\n" + inner)], ["outer", "outer.inner"])
        self.assertEqual([i["function"] for i in self.items("class Box:\n" + inner)], ["Box.inner"])

    def test_one_item_for_functions_with_one_name(self):
        (one,) = self.items(fn("f", lines=81) + fn("f", lines=90) + fn("f", lines=85))
        self.assertEqual(one["title"], "`f()` is 90 lines with 0 branches")

    def test_recent_commits_are_in_the_problem(self):
        text = fn("long", lines=81)
        self.assertIn("3 commits", self.items(text, {"a.py": 3})[0]["problem"])
        self.assertIn("커밋 3개", self.items(text, {"a.py": 3}, lang="ko")[0]["problem"])
        self.assertEqual(self.items(text, {"a.py": 2}), self.items(text))
        self.assertNotIn("commits", self.items(text)[0]["problem"])

    def test_files_that_are_not_readable_python(self):
        self.write({"bad.py": "def f(:\n" * 90, "a.js": fn("f", lines=90)})
        self.assertEqual(health_checks.long_function_items(self.repo, ["bad.py", "a.js", "gone.py"], {}),
                         ([], ["bad.py"]))

    def test_same_result_for_any_order_of_paths(self):
        self.write({"b.py": fn("g", lines=99), "a.py": fn("z", lines=99) + fn("b", lines=99)})
        got, _ = health_checks.long_function_items(self.repo, ["b.py", "a.py"], {})
        self.assertEqual([(i["path"], i["function"]) for i in got], [("a.py", "b"), ("a.py", "z"), ("b.py", "g")])
        self.assertEqual(json.dumps(got),
                         json.dumps(health_checks.long_function_items(self.repo, ["a.py", "b.py"], {})[0]))

    def test_what_counts_as_a_branch(self):
        for source, count in (
                ("x = 1", 0),
                ("if a: pass\nelif b: pass\nelse: pass", 2),
                ("for a in b: pass", 1),
                ("async def f():\n async for a in b: pass", 1),
                ("while a: pass", 1),
                ("try: pass\nexcept A: pass\nexcept B: pass\nfinally: pass", 2),
                ("x = a if b else c", 1),
                ("x = [a for a in b if a if c]", 2),
                ("x = {a for a in b}", 0),
                ("x = a and b", 1),
                ("x = a or b", 1),
                ("x = a and b and c or d", 3),
                ("with a: pass", 0)):
            with self.subTest(source=source):
                self.assertEqual(branches(source), count)

    @unittest.skipIf(sys.version_info < (3, 10), "match needs Python 3.10")
    def test_each_case_is_a_branch(self):
        self.assertEqual(branches("match a:\n case 1: pass\n case _: pass"), 2)


class NotChecked(unittest.TestCase):
    def lines(self, names, paths, **more):
        m = area_map(*names)
        return health_checks.not_checked(m, health_map.assign(m, paths), paths, **more)

    def test_kotlin_only(self):
        (line,) = self.lines(["app"], ["app/A.kt", "app/B.kt"])
        self.assertIn("Kotlin", line)

    def test_nothing_for_python_and_text(self):
        self.assertEqual(self.lines(["app", "docs"], ["app/a.py", "docs/a.md", "docs/b.json"]), [])

    def test_areas_whose_imports_are_not_read(self):
        paths = ["web/a.ts", "db/a.go", "mixed/a.go", "mixed/a.py", "outside.rs"]
        for lang in ("en", "ko"):
            rings, functions = self.lines(["web", "db", "mixed"], paths, lang=lang)
            self.assertIn("db (Go)", rings)
            self.assertNotIn("mixed", rings)
            self.assertNotIn("web", rings)
            self.assertIn("Go, TypeScript", functions)
            self.assertNotIn("Rust", functions)


    def test_python_that_cannot_be_parsed(self):
        for lang in ("en", "ko"):
            (line,) = self.lines(["app"], ["app/a.py"], lang=lang, unparsed=["app/%d.py" % n for n in range(12)])
            self.assertIn("app/0.py, app/1.py", line)
            self.assertTrue(line.endswith("app/9.py (+2)"), line)


    def test_files_too_big_to_read_their_imports(self):
        for lang in ("en", "ko"):
            (line,) = self.lines(["app"], ["app/a.py"], lang=lang, too_big=["app/a.py"])
            self.assertTrue("app/a.py" in line and "import" in line, line)


class Names(Case):
    """One name for a function, however an agent writes it."""

    def test_qualified(self):
        self.write({"a.py": "class Store:\n    def next_id(self): pass\n    def load(self): pass\n"
                            "    @property\n    def size(self): pass\n    @size.setter\n    def size(self, v): pass\n"
                            "class Other:\n    def load(self): pass\n    def run(self): pass\n"
                            "def run():\n    def inner(): pass\n",
                    "bad.py": "class Store:\n    def next_id(: pass\n", "a.js": "class Store { next_id() {} }\n"})
        for path, name, wanted in (("a.py", "next_id", "Store.next_id"), ("a.py", "Store.next_id", "Store.next_id"),
                                   ("a.py", "size", "Store.size"), ("a.py", "inner", "run.inner"),
                                   ("a.py", "load", "load"), ("a.py", "run", "run"), ("a.py", "gone", "gone"),
                                   ("a.py", "-", "-"), ("a.py", "id", "id"), ("bad.py", "next_id", "next_id"),
                                   ("a.js", "next_id", "next_id"), ("none.py", "next_id", "next_id")):
            with self.subTest(path=path, name=name):
                self.assertEqual(health_checks.qualified(self.repo, path, name), wanted)


class Strings(unittest.TestCase):
    def test_every_language_has_the_same_strings(self):
        self.assertEqual(set(health_checks.STR["en"]), set(health_checks.STR["ko"]))


if __name__ == "__main__":
    unittest.main()
