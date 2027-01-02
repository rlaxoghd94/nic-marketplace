"""Acceptance tests: the records of a health check go to the factory home and the checked repository stays as it
is (R2-AC4..AC8, R3-AC1..AC7, R13-AC6).

    python3 -m unittest discover -s scripts -p 'test_health_home.py' -v
"""
import glob
import hashlib
import importlib
import json
import os
import re
import subprocess
import sys
import unittest
from unittest import mock

import health_fixture

health_fixture.guard()

import health  # noqa: E402

HANGUL = re.compile("[\uac00-\ud7a3]")

INJECTED = "x; touch pwned"
# The commands of R2-AC8.
READERS = (("plan",), ("next", "--slots", "9"), ("release", "x"), ("report", "cli"))

# Loads one test module as a Python 3.10 would and prints (tests skipped, tests run, failures and errors).
AS_3_10 = """
import io, sys, unittest
sys.path.insert(0, sys.argv[1])
sys.version_info = (3, 10, 0, "final", 0)
# discover, as the test command does: it turns a SkipTest raised at import into a skipped test
suite = unittest.defaultTestLoader.discover(sys.argv[1], pattern=sys.argv[2] + ".py")
result = unittest.TextTestRunner(stream=io.StringIO()).run(suite)
print(len(result.skipped), result.testsRun, len(result.failures) + len(result.errors))
"""


class PythonVersion(unittest.TestCase):
    def test_r2_ac4_below_3_11_says_why_and_exits_nonzero(self):
        for version in [(3, 10), (3, 8)]:
            code, message = health.python_problem(version)
            self.assertNotEqual(code, 0, version)
            self.assertIn("Python 3.11", message)
        for version in [(3, 11), (3, 13)]:
            self.assertEqual(health.python_problem(version), (0, ""), version)

    def test_r2_ac6_guard_skips_below_3_11(self):
        with self.assertRaises(unittest.SkipTest):
            health_fixture.guard((3, 10))
        health_fixture.guard((3, 11))

    def test_r2_ac6_every_health_test_module_skips_instead_of_failing(self):
        modules = sorted(os.path.basename(p)[:-3] for p in glob.glob(os.path.join(health_fixture.SCRIPTS,
                                                                                  "test_health*.py")))
        for module in modules:
            if module == "test_health_docs":  # needs no engine module
                continue
            with self.subTest(module):
                try:
                    done = subprocess.run([sys.executable, "-B", "-c", AS_3_10, health_fixture.SCRIPTS, module],
                                          capture_output=True, text=True, timeout=60)
                except subprocess.TimeoutExpired:
                    self.fail("its tests ran instead of being skipped")
                self.assertEqual(done.returncode, 0, done.stderr)
                skipped, run, broken = (int(n) for n in done.stdout.split())
                self.assertEqual((broken, skipped), (0, run), done.stdout)
                self.assertGreater(skipped, 0)


class Records(health_fixture.HealthCase):
    def plan(self, repo, **where):
        """`HK plan` on `repo`: (the JSON it printed, the paths in the map it wrote)."""
        planned = self.ok(self.hk("plan", repo=repo, **where))
        return planned, set(self.read_json(planned["records"], "map.json")["files"])

    def test_r2_ac5_result_does_not_depend_on_where_it_runs(self):
        repo = self.make_repo("alpha-svc", inside=False)
        other = self.make_repo("beta-svc", files={"pyproject.toml": '[project]\nname = "b"\n',
                                                  "other/thing.py": "n = 1\n"})
        away, away_files = self.plan(repo, cwd=other)
        self.assertEqual(away["records"], self.records("alpha-svc"))
        self.forget("alpha-svc")
        here = self.ok(self.hk("plan", cwd=repo))
        self.assertEqual(here["records"], away["records"])
        self.assertEqual(set(self.read_json(here["records"], "map.json")["files"]), away_files)
        self.assertEqual(away_files, set(health_fixture.FILES))

    def test_r2_ac7_outside_a_repository_lists_the_repositories_with_records(self):
        for name in ("alpha-svc", "gamma-svc"):
            self.plan(self.make_repo(name))
        plain = os.path.join(self.home, "notes")
        os.mkdir(plain)
        before = health_fixture.tree(self.tmp)
        for command in ("plan", "report"):
            with self.subTest(command):
                result = self.hk(command, repo=plain)
                self.assertNotEqual(result.code, 0)
                self.assertEqual(sorted(result.out.splitlines()), ["alpha-svc", "gamma-svc"], result.err)
                self.assertEqual(health_fixture.tree(self.tmp), before)

    def test_r3_ac1_plan_writes_under_the_home_and_leaves_the_repository(self):
        repo = self.make_repo("alpha-svc", inside=False)
        before = health_fixture.tree(repo)
        planned = self.ok(self.hk("plan", repo=repo))
        records = self.records("alpha-svc")
        self.assertEqual(planned["records"], records)
        for name in ("map.json", "graph.json", "state.json"):
            self.assertTrue(os.path.isfile(os.path.join(records, name)), name)
        self.assertEqual(self.git(repo, "status", "--porcelain", "--ignored"), "")
        self.assertFalse(os.path.exists(os.path.join(repo, ".health-keeper")))
        self.assertEqual([p for p in health_fixture.tree(repo) if not p.startswith(".git/")],
                         [p for p in before if not p.startswith(".git/")])

    def _without_a_home(self):
        repo = self.make_repo("alpha-svc", inside=False, registered=False, marker=False)
        before = health_fixture.tree(self.tmp)
        result = self.hk("plan", repo=repo)
        return result, before, health_fixture.tree(self.tmp)

    def test_r3_ac2_without_a_home_nothing_is_checked(self):
        result, before, after = self._without_a_home()
        self.assertEqual(result.code, 2, result.err)
        self.assertIn("/the-factory:init", result.err)
        self.assertEqual(after, before)

    def test_r13_ac6_message_before_a_home_is_found_is_english(self):
        result, _, _ = self._without_a_home()
        self.assertNotEqual(result.code, 0)
        self.assertIn("/the-factory:init", result.err)
        self.assertIsNone(HANGUL.search(result.out + result.err), result.out + result.err)

    def test_r3_ac3_two_repositories_keep_separate_records(self):
        config = {"pyproject.toml": '[project]\nname = "demo"\n'}
        a = self.make_repo("alpha-svc", files=dict(config, **{"one/first.py": "n = 1\n"}))
        b = self.make_repo("beta-svc", files=dict(config, **{"two/second.py": "n = 2\n"}))
        self.plan(a)
        self.plan(b)
        for name, own in (("alpha-svc", "one/first.py"), ("beta-svc", "two/second.py")):
            files = set(self.read_json(self.records(name), "map.json")["files"])
            self.assertEqual(files, {"pyproject.toml", own}, name)

    def test_r3_ac4_records_inside_the_repository_are_not_reviewed(self):
        # The home is the top of the checked repository, and .the-factory/ is tracked.
        self.git(self.home, "init", "-q", "-b", "main")
        for name, text in health_fixture.FILES.items():
            self.put(self.home, name, text)
        self.put(self.home, ".the-factory/wiki/tool.py", "n = 1\n")
        self.commit(self.home, "init")
        first, first_files = self.plan(self.home)
        self.assertEqual(first["records"], self.records("home"))
        second, second_files = self.plan(self.home)
        for files in (first_files, second_files):
            self.assertEqual([p for p in files if p.startswith(".the-factory/")], [])
            self.assertEqual(files, set(health_fixture.FILES))
        self.assertEqual((second["run"], second["snapshot"]), (first["run"], first["snapshot"]))
        self.assertFalse(second["unchanged"])

    def test_r3_ac5_a_subfolder_uses_the_records_of_the_top(self):
        repo = self.make_repo("alpha-svc")
        top, top_files = self.plan(repo)
        self.forget("alpha-svc")
        sub, sub_files = self.plan(os.path.join(repo, "lib"))
        self.assertEqual(sub["records"], top["records"])
        self.assertEqual(sub_files, top_files)
        self.assertEqual(os.listdir(os.path.dirname(self.records("alpha-svc"))), ["alpha-svc"])

    def _same_records_from_a_worktree(self, main, name, worktree):
        self.git(main, "worktree", "add", "-q", "-b", "topic", worktree)
        from_main, main_files = self.plan(main)
        self.assertEqual(from_main["records"], self.records(name))
        self.forget(name)
        from_worktree, worktree_files = self.plan(worktree)
        self.assertEqual(from_worktree["records"], from_main["records"])
        self.assertEqual(worktree_files, main_files)
        self.assertEqual(os.listdir(os.path.dirname(self.records(name))), [name])

    def test_r3_ac6_worktree_of_a_registered_repository(self):
        main = self.make_repo("alpha-svc", inside=False)
        self._same_records_from_a_worktree(main, "alpha-svc", os.path.join(self.tmp, "elsewhere", "feature-x"))

    def test_r3_ac6_worktree_of_an_unregistered_repository(self):
        main = self.make_repo("services/svc", registered=False)
        worktree = os.path.join(self.home, ".the-factory", "some-topic", "wt", "T1")
        self._same_records_from_a_worktree(main, "services-svc", worktree)


class Unfinished(health_fixture.HealthCase):
    """Helpers for a check that has tasks handed out."""

    def unfinished(self):
        """plan, start and the first next: (repo, the path of state.json)."""
        repo = self.make_repo("alpha-svc")
        planned = self.ok(self.main("plan", repo=repo))
        self.ok(self.main("start", planned["run"], repo=repo))
        parallel = importlib.import_module("parallel")
        with mock.patch.object(parallel, "sample", lambda *a, **k: (0.2, 50)):
            step = self.ok(self.main("next", "--slots", "9", repo=repo))
        self.assertTrue(step["tasks"], step)
        return repo, os.path.join(self.records("alpha-svc"), "state.json")

    def contents(self):
        """{path: sha256} of every file of the records."""
        root, found = self.records("alpha-svc"), {}
        for path in health_fixture.tree(root):
            if not path.endswith("/"):
                with open(os.path.join(root, path), "rb") as stream:
                    found[path] = hashlib.sha256(stream.read()).hexdigest()
        return found

    def tamper(self, state_path, original, what):
        """Write `original` (the decoded state.json) with a task ID or the run replaced by INJECTED."""
        state = json.loads(json.dumps(original))
        if what == "task":
            first = next(iter(state["queue"]))
            state["queue"][INJECTED] = state["queue"].pop(first)
        else:
            state["run"] = INJECTED
        with open(state_path, "w", encoding="utf-8") as stream:
            json.dump(state, stream, ensure_ascii=False)

    def refused(self, repo, command, says):
        before = self.contents()
        result = self.hk(*command, repo=repo)
        self.assertNotEqual(result.code, 0, result.out)
        self.assertNotIn("touch pwned", result.out)
        self.assertEqual(result.out, "")
        self.assertRegex(result.err, says)
        self.assertNotIn("touch pwned", result.err)
        self.assertEqual(len(result.err.strip().splitlines()), 1, result.err)
        self.assertTrue(result.err.startswith("Health Keeper \u00b7 "), result.err)
        self.assertEqual(self.contents(), before)


class Ids(Unfinished):
    def test_r2_ac8_a_malformed_id_in_the_state_stops_every_command(self):
        repo, state_path = self.unfinished()
        original = self.read_json(state_path)
        for what in ("task", "run"):
            for command in READERS:
                with self.subTest(what=what, command=command[0]):
                    self.tamper(state_path, original, what)
                    self.refused(repo, command, "손상")


class IdsInEnglish(Unfinished):
    language = "en"

    def test_r2_ac8_the_message_is_in_the_language_of_the_home(self):
        repo, state_path = self.unfinished()
        self.tamper(state_path, self.read_json(state_path), "task")
        self.refused(repo, ("next", "--slots", "9"), "(?i)corrupt")


class Version(health_fixture.HealthCase):
    def test_r3_ac7_records_of_the_new_form_are_version_2(self):
        repo = self.make_repo("alpha-svc")
        records = self.records("alpha-svc")
        planned = self.ok(self.main("plan", repo=repo))
        for name in ("map.json", "graph.json", "state.json"):
            with self.subTest(name):
                self.assertEqual(self.read_json(records, name)["version"], 2)
        done = self.complete(repo, answer=lambda shown: {"issues": [{}]}
                             if shown["mode"] == "review" and shown["area"] == "lib" else {})
        self.assertEqual(done["run"], planned["run"])
        published = self.read_json(records, "runs", done["run"] + ".json")
        self.assertEqual(published["version"], 2)
        self.assertTrue(published["issues"], published)
        self.ok(self.main("ignore", published["issues"][0]["id"], "사유", repo=repo))
        names = ["tools.json", "ignored.json", "state.json"]
        names += ["bundles/%s/%s.json" % pair for pair in published["records"].items()
                  if os.path.isfile(os.path.join(records, "bundles", pair[0], pair[1] + ".json"))]
        for name in names:
            with self.subTest(name):
                self.assertEqual(self.read_json(records, name)["version"], 2)

    def test_r3_ac7_a_state_of_the_new_form_with_version_1_is_refused(self):
        repo = self.make_repo("alpha-svc")
        planned = self.ok(self.main("plan", repo=repo))
        self.ok(self.main("start", planned["run"], repo=repo))
        state_path = os.path.join(self.records("alpha-svc"), "state.json")
        state = self.read_json(state_path)
        state["version"] = 1
        with open(state_path, "w", encoding="utf-8") as stream:
            json.dump(state, stream, ensure_ascii=False)
        with open(state_path, "rb") as stream:
            before = stream.read()
        for command in (("next", "--slots", "9"), ("plan",)):
            with self.subTest(command[0]):
                result = self.hk(*command, repo=repo)
                self.assertEqual(result.code, 2, result.out + result.err)
                with open(state_path, "rb") as stream:
                    self.assertEqual(stream.read(), before)


if __name__ == "__main__":
    unittest.main()
