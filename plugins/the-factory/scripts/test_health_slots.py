"""Acceptance tests: how many reviewers a health check runs at once and when it gives up on a task
(R6-AC3, AC6, AC7, AC9..AC16).

    python3 -m unittest discover -s scripts -p 'test_health_slots.py' -v

`parallel.sample`, `parallel.clock` and `checks.collect` are replaced, so nothing depends on the load of this
machine and no lint tool runs.
"""
import concurrent.futures
import contextlib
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

PLENTY = (0.2, 50)  # CPU busy fraction, free memory percent

# Runs health.main(argv) with sleeping replaced by a clock that only counts, so the default time limit of `wait`
# can be observed without waiting for it. Prints the seconds that passed on that clock as its last line.
FAKE_SLEEP = """
import subprocess, sys, time
sys.path.insert(0, sys.argv[1])
passed = [0.0]
real_time, real_monotonic = time.time, time.monotonic
start_time, start_monotonic = real_time(), real_monotonic()
def sleep(seconds):
    passed[0] += seconds
time.sleep = sleep
time.time = lambda: start_time + passed[0]
time.monotonic = lambda: start_monotonic + passed[0]
import health
code = health.main(sys.argv[2:])
print()
print(passed[0])
sys.exit(code)
"""


def modules(*names):
    """A repository of independent modules, one folder (= one bundle, area = folder name) each."""
    files = {"pyproject.toml": '[project]\nname = "demo"\n'}
    for number, name in enumerate(names):
        files[name + "/value.py"] = "def call():\n    return %d\n" % number
    return files


def many(count):
    return modules(*("m%02d" % n for n in range(count)))


def handed(step):
    """Every task that is out after a `next`: the ones still open and the new ones."""
    return step.get("active", []) + step.get("tasks", [])


def areas(step):
    return [job["area"] for job in handed(step)]


class SlotCase(health_fixture.HealthCase):
    sample = PLENTY

    def setUp(self):
        super().setUp()
        self.now = 1_800_000_000  # what parallel.clock() returns in the tests that call use_clock()

    def patch(self, module, name, value):
        patcher = mock.patch.object(importlib.import_module(module), name, value)
        patcher.start()
        self.addCleanup(patcher.stop)

    def use_clock(self):
        self.patch("parallel", "clock", lambda: self.now)

    def begin(self, repo):
        """plan and start in this process. Returns what `plan` printed."""
        self.patch("parallel", "sample", lambda: self.sample)
        self.patch("checks", "collect", lambda mapping, run: [])
        planned = self.ok(self.main("plan", repo=repo))
        if planned["status"] == "planned":
            self.ok(self.main("start", planned["run"], repo=repo))
        return planned

    def step(self, repo, slots=9):
        return self.ok(self.main("next", "--slots", str(slots), repo=repo))

    def job(self, step, area, mode="review"):
        found = [j for j in handed(step) if j["area"] == area]
        self.assertEqual(len(found), 1, "no single task for %s: %r" % (area, step))
        if "mode" in found[0]:
            self.assertEqual(found[0]["mode"], mode)
        return found[0]

    def release(self, task, repo):
        self.ok(self.main("release", task, repo=repo))

    def drain(self, repo, never=()):
        """Do every task until the check is complete; no task of an area in `never` may be handed out."""
        done = []
        for _ in range(100):
            step = self.step(repo)
            for area in never:
                self.assertNotIn(area, areas(step), step)
            if step["status"] == "complete":
                return done
            self.assertTrue(handed(step), "neither complete nor anything to do: %r" % step)
            for job in handed(step):
                self.do_task(job["task"], repo)
                done.append((job["area"], job["mode"]))
        self.fail("the check does not end")

    def run_record(self, name, run):
        return self.read_json(self.records(name), "runs", run + ".json")

    def bundle_key(self, name, area):
        bundles = self.read_json(self.records(name), "graph.json")["bundles"]
        keys = [key for key, bundle in bundles.items() if bundle["area"] == area]
        self.assertEqual(len(keys), 1, area)
        return keys[0]

    def submit_only(self, task, repo):
        data = json.dumps(self.submission(self.show(task, repo)), ensure_ascii=False)
        self.ok(self.main("submit", task, repo=repo, stdin=data))


class Budget(unittest.TestCase):
    def test_r6_ac3_low_memory_lowers_the_limit_to_one(self):
        parallel = importlib.import_module("parallel")
        budget = parallel.budget({}, 9, (0.2, 10))
        self.assertEqual((budget["limit"], budget["reason"]), (1, "memory-low"))


class Slots(SlotCase):
    def test_r6_ac6_never_more_than_nine_are_out_and_nine_is_reached(self):
        repo = self.make_repo("alpha-svc", files=many(24))
        self.begin(repo)
        peak = 0
        for _ in range(60):
            step = self.step(repo, slots=50)
            if step["status"] == "complete":
                break
            out = [job["task"] for job in handed(step)]
            self.assertEqual(len(out), len(set(out)), step)
            self.assertLessEqual(len(out), 9, step)
            self.assertTrue(out, step)
            peak = max(peak, len(out))
            self.do_task(out[0], repo)
        else:
            self.fail("the check does not end")
        self.assertEqual(peak, 9)

    def test_r6_ac11_six_first_then_one_more_after_an_accept(self):
        repo = self.make_repo("alpha-svc", files=many(24))
        planned = self.begin(repo)
        self.assertGreaterEqual(planned["reviews"], 20)

        first = self.step(repo)
        self.assertEqual(len(first["tasks"]), 6, first)

        # Nothing was accepted: asking again neither hands out more nor raises the limit.
        again = self.step(repo)
        self.assertEqual((len(again["tasks"]), again["limit"]), (0, 6), again)

        for job in first["tasks"][:2]:
            self.do_task(job["task"], repo)
        second = self.step(repo)
        self.assertEqual((len(second["tasks"]), second["limit"], len(second["active"])), (3, 7, 4), second)

        # Submitted but not accepted still counts as out.
        for job in handed(second):
            self.submit_only(job["task"], repo)
        third = self.step(repo)
        self.assertEqual(third["tasks"], [], third)
        self.assertEqual(len(third["active"]), 7, third)


class Submitting(SlotCase):
    def two_tasks(self, name="alpha-svc"):
        repo = self.make_repo(name, files=modules("left", "right"))
        self.begin(repo)
        step = self.step(repo)
        return repo, self.job(step, "left")["task"], self.job(step, "right")["task"]

    def test_r6_ac7_wait_ends_when_every_task_is_submitted(self):
        for submitted_first in (0, 1):
            with self.subTest(submitted_first=submitted_first):
                repo, *tasks = self.two_tasks("repo-%d" % submitted_first)
                done, open_ = tasks[submitted_first], tasks[1 - submitted_first]
                self.submit_only(done, repo)

                early = self.hk("wait", *tasks, "--timeout", "1", repo=repo)
                self.assertEqual(early.code, 1, early.err)
                printed = json.loads(early.out)
                self.assertEqual((printed["submitted"], printed["pending"]), ([done], [open_]))

                self.submit_only(open_, repo)
                late = self.hk("wait", *tasks, "--timeout", "1", repo=repo)
                self.assertEqual(late.code, 0, late.err)
                self.assertEqual(json.loads(late.out)["pending"], [])

    def test_r6_ac9_nine_submissions_at_once_are_all_kept(self):
        repo = self.make_repo("alpha-svc", files=many(15))
        planned = self.begin(repo)
        for _ in range(10):
            step = self.step(repo)
            tasks = [job["task"] for job in handed(step)]
            if len(tasks) >= 9:
                break
            self.do_task(tasks[0], repo)
        self.assertEqual(len(tasks), 9, step)
        data = {}
        for number, task in enumerate(tasks):
            data[task] = self.submission(self.show(task, repo), overview="요약 %d" % number)

        with concurrent.futures.ThreadPoolExecutor(len(tasks)) as pool:
            results = list(pool.map(
                lambda task: self.hk("submit", task, repo=repo, stdin=json.dumps(data[task], ensure_ascii=False)),
                tasks))

        self.assertEqual([(r.code, r.err) for r in results if r.code != 0], [])
        for task in tasks:
            stored = self.read_json(self.records("alpha-svc"), "work", planned["run"], task + ".json")
            self.assertEqual(stored["result"], data[task], task)

    def test_r6_ac10_a_lease_outlasts_the_time_limit_of_wait(self):
        parallel = importlib.import_module("parallel")
        self.assertEqual((parallel.LEASE_SECONDS, parallel.WAIT_SECONDS), (1800, 1500))

        repo, task, _ = self.two_tasks()
        try:
            refused = subprocess.run(
                ["sh", health_fixture.LAUNCHER, "--repo", repo, "wait", task, "--timeout", "1800"],
                cwd=self.tmp, capture_output=True, text=True, timeout=10)
        except subprocess.TimeoutExpired:
            self.fail("wait --timeout 1800 waited instead of refusing")
        self.assertEqual(refused.returncode, 2, refused.stderr)
        self.assertTrue(refused.stderr.strip())

    def test_r6_ac10_wait_without_a_timeout_gives_up_after_1500_seconds(self):
        repo, task, _ = self.two_tasks()
        try:
            done = subprocess.run(
                [sys.executable, "-B", "-c", FAKE_SLEEP, health_fixture.SCRIPTS, "--repo", repo, "wait", task],
                cwd=self.tmp, capture_output=True, text=True, timeout=30)
        except subprocess.TimeoutExpired:
            self.fail("wait did not end although 1,500 s passed on the replaced clock")
        self.assertEqual(done.returncode, 1, done.stderr)
        passed = float(done.stdout.split()[-1])
        self.assertTrue(1499 <= passed <= 1560, "gave up after %s s" % passed)


class GivingUp(SlotCase):
    GONE = "abandoned_pkg"

    def abandoned_check(self, how=("release", "release"), name="alpha-svc"):
        """A check in which the review of GONE ends `how` twice and everything else is done.

        Returns (repo, what plan printed).
        """
        self.use_clock()
        repo = self.make_repo(name, files=modules(self.GONE, "kept_pkg"))
        planned = self.begin(repo)
        step = self.step(repo)
        task = self.job(step, self.GONE)["task"]
        # Only the abandoned one stays open, so that moving the clock touches nothing else.
        for other in handed(step):
            if other["task"] != task:
                self.do_task(other["task"], repo)
        for attempt, way in enumerate(how):
            if way == "release":
                self.release(task, repo)
            else:
                self.now += 1801
            step = self.step(repo)
            if attempt == 0:
                task = self.job(step, self.GONE)["task"]  # handed out a second time
        self.assertNotIn(self.GONE, areas(step), step)
        if step["status"] != "complete":
            self.drain(repo, never=[self.GONE])
        return repo, planned

    def assert_given_up(self, planned, name="alpha-svc"):
        run = self.run_record(name, planned["run"])
        self.assertEqual(run["unreviewed"],
                         [{"key": self.bundle_key(name, self.GONE), "area": self.GONE, "mode": "review"}])
        with open(os.path.join(self.records(name), "report.html"), encoding="utf-8") as stream:
            page = stream.read()
        sections = [part for part in re.split(r"<h3\b", page)[1:]
                    if "미확인 사항과 도구 실행" in part.split("</h3>")[0]]
        self.assertEqual(len(sections), 1, "one section of open points expected")
        self.assertIn(self.GONE, sections[0].split("</h3>", 1)[1])

    def test_r6_ac12_a_task_released_twice_is_given_up(self):
        _, planned = self.abandoned_check()
        self.assert_given_up(planned)

    def test_r6_ac12_a_connect_task_is_given_up_the_same_way(self):
        files = {"pyproject.toml": '[project]\nname = "demo"\n',
                 "a/value.py": "def call():\n    return 1\n",
                 "b/entry.py": "from a.value import call\nprint(call())\n"}
        repo = self.make_repo("alpha-svc", files=files)
        self.begin(repo)
        self.drain(repo)
        self.put(repo, "a/value.py", "def call():\n    return 2\n")
        self.commit(repo)
        planned = self.begin(repo)
        changed = self.job(self.step(repo), "a")["task"]
        self.do_task(changed, repo, summary={"call": "now returns something else"})
        task = self.job(self.step(repo), "b", mode="connect")["task"]
        self.release(task, repo)
        task = self.job(self.step(repo), "b", mode="connect")["task"]
        self.release(task, repo)
        step = self.step(repo)
        self.assertEqual((step["status"], areas(step)), ("complete", []), step)
        self.assertEqual(self.run_record("alpha-svc", planned["run"])["unreviewed"],
                         [{"key": self.bundle_key("alpha-svc", "b"), "area": "b", "mode": "connect"}])

    def test_r6_ac13_a_lease_that_expires_twice_is_given_up(self):
        _, planned = self.abandoned_check(how=("expire", "expire"))
        self.assert_given_up(planned)

    def test_r6_ac13_a_release_and_an_expiry_count_together(self):
        for how in (("release", "expire"), ("expire", "release")):
            with self.subTest(how=how):
                name = "-".join(how)
                _, planned = self.abandoned_check(how=how, name=name)
                self.assert_given_up(planned, name=name)

    def test_r6_ac13_a_lease_is_not_taken_back_before_it_expires(self):
        self.use_clock()
        repo = self.make_repo("alpha-svc", files=modules(self.GONE))
        self.begin(repo)
        task = self.job(self.step(repo), self.GONE)["task"]
        self.now += 1799
        self.assertEqual(self.job(self.step(repo), self.GONE)["task"], task)

    def test_r6_ac14_a_bundle_that_imports_an_abandoned_one_is_reviewed(self):
        files = {"pyproject.toml": '[project]\nname = "demo"\n',
                 "a/value.py": "def call():\n    return 1\n",
                 "b/entry.py": "from a.value import call\nprint(call())\n"}
        repo = self.make_repo("alpha-svc", files=files)
        planned = self.begin(repo)
        step = self.step(repo)
        task = self.job(step, "a")["task"]
        for other in handed(step):
            if other["task"] != task:
                self.do_task(other["task"], repo)
        self.release(task, repo)
        task = self.job(self.step(repo), "a")["task"]
        self.release(task, repo)

        a, b = (self.bundle_key("alpha-svc", area) for area in ("a", "b"))
        step = self.step(repo)
        self.assertNotIn("a", areas(step), step)
        task = self.job(step, "b")["task"]
        shown = self.show(task, repo)
        self.assertEqual(shown["imports"], {a: {"unreviewed": True}})
        # The reviewer claims the link is fine; there is nothing it could have checked it against.
        self.do_task(task, repo, shown=shown, checks={a: {"status": "verified", "reason": "확인함"}})
        self.drain(repo, never=["a"])

        run = self.run_record("alpha-svc", planned["run"])
        record = self.read_json(self.records("alpha-svc"), "bundles", b, run["records"][b] + ".json")
        self.assertEqual(record["checks"][a]["status"], "uncertain")
        self.assertEqual([u["area"] for u in run["unreviewed"]], ["a"])

    def test_r6_ac15_candidates_of_an_abandoned_challenge_stay_uncertain(self):
        repo = self.make_repo("alpha-svc", files=modules("faulty"))
        planned = self.begin(repo)
        for job in handed(self.step(repo)):
            found = [{}, {"symbol": "other"}] if job["area"] == "faulty" else []
            self.do_task(job["task"], repo, issues=found)
        task = self.job(self.step(repo), "faulty", mode="challenge")["task"]
        candidates = sorted(c["id"] for c in self.show(task, repo)["candidates"])
        self.assertEqual(len(candidates), 2)
        self.release(task, repo)
        task = self.job(self.step(repo), "faulty", mode="challenge")["task"]
        self.release(task, repo)

        step = self.step(repo)
        self.assertEqual((step["status"], areas(step)), ("complete", []), step)
        run = self.run_record("alpha-svc", planned["run"])
        self.assertEqual(sorted(run["unverified"]), candidates)
        self.assertEqual(run["issues"], [])

    def test_r6_ac16_the_next_check_hands_out_the_abandoned_bundle_again(self):
        repo, first = self.abandoned_check()
        second = self.ok(self.main("plan", repo=repo))
        self.assertFalse(second["unchanged"], second)
        self.assertNotEqual(second["run"], first["run"])
        self.ok(self.main("start", second["run"], repo=repo))
        step = self.step(repo)
        self.assertIn(self.GONE, [j["area"] for j in step["tasks"]], step)
        self.assertEqual(self.job(step, self.GONE)["mode"], "review")


if __name__ == "__main__":
    unittest.main()
