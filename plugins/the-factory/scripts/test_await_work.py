"""Tests for await_work.py. Each test runs the script against a brief and a work file with set mtimes.

Run: python3 -m unittest discover -s scripts -p 'test_*.py'
"""
import os
import subprocess
import sys
import tempfile
import threading
import time
import unittest

SCRIPT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "await_work.py")
T0 = 1_700_000_000

SKELETON = """STATUS: RUNNING
Ranges: api abc1234..def5678
## Acceptance criteria
| AC | repo | verdict | evidence |
| --- | --- | --- | --- |
| R1-AC1 | api | PASS | `make test` -> ok |
| R1-AC2 | api | UNVERIFIED (not reached) | |
| R1-AC3 | api | UNVERIFIED (not reached) | |
"""


class Files(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.work = os.path.join(tmp.name, "v1-verifier.md")
        self.brief = os.path.join(tmp.name, "v1-verifier.brief.md")
        self.write(self.brief, "Topic: t\n", T0)

    def write(self, path, text, mtime):
        with open(path, "w", encoding="utf-8") as f:
            f.write(text)
        os.utime(path, (mtime, mtime))


class Await(Files):
    def run_it(self, role="verifier", timeout="0.3", brief=None):
        out = subprocess.run(
            [sys.executable, "-B", SCRIPT, "--work", self.work, "--brief", brief or self.brief,
             "--role", role, "--timeout", timeout, "--interval", "0.05"],
            capture_output=True, text=True, timeout=20)
        return out.returncode, out.stdout.strip()

    def test_no_work_file_times_out(self):
        self.assertEqual(self.run_it(), (1, "no work file yet"))

    def test_running_skeleton_is_not_finished(self):
        self.write(self.work, SKELETON, T0 + 10)
        code, out = self.run_it()
        self.assertEqual(code, 1)
        self.assertIn("still running", out)
        self.assertIn("1 of 3", out)

    def test_previous_rounds_file_is_stale(self):
        self.write(self.work, "STATUS: FAIL\n", T0 - 10)
        code, out = self.run_it()
        self.assertEqual(code, 1)
        self.assertIn("stale", out)

    def test_new_terminal_file_is_finished(self):
        self.write(self.work, "STATUS: PASS\n", T0 + 10)
        self.assertEqual(self.run_it(), (0, "STATUS: PASS"))

    def test_new_file_without_status_is_malformed(self):
        self.write(self.work, "## Acceptance criteria\n", T0 + 10)
        code, out = self.run_it()
        self.assertEqual(code, 2)
        self.assertIn("no STATUS", out)

    def test_status_of_another_role_is_malformed(self):
        self.write(self.work, "STATUS: DONE\n", T0 + 10)
        code, out = self.run_it()
        self.assertEqual(code, 2)
        self.assertIn("DONE", out)
        self.write(self.work, "STATUS: PASS | FAIL | INCOMPLETE\n", T0 + 10)
        self.assertEqual(self.run_it()[0], 2)

    def test_becomes_terminal_while_waiting(self):
        self.write(self.work, SKELETON, T0 + 10)
        timer = threading.Timer(0.4, self.write, (self.work, SKELETON.replace("RUNNING", "INCOMPLETE"), T0 + 20))
        timer.start()
        self.addCleanup(timer.cancel)
        started = time.monotonic()
        self.assertEqual(self.run_it(timeout="10"), (0, "STATUS: INCOMPLETE"))
        self.assertLess(time.monotonic() - started, 8)

    def test_each_role_has_its_own_statuses(self):
        for role, status, code in (("implementer", "BLOCKED", 0), ("planner", "SPEC-GAP", 0),
                                   ("explorer", "BLOCKED", 2), ("risk-reviewer", "PARTIAL", 2),
                                   ("explorer", "DONE", 0), ("explorer", "PARTIAL", 0),
                                   ("the-factory:simplifier", "PARTIAL", 0)):
            self.write(self.work, "STATUS: %s\n" % status, T0 + 10)
            self.assertEqual(self.run_it(role=role)[0], code, (role, status))

    def test_usage_errors_exit_2_at_once(self):
        self.write(self.work, "STATUS: PASS\n", T0 + 10)
        self.assertEqual(self.run_it(role="janitor", timeout="10")[0], 2)
        self.assertEqual(self.run_it(brief=self.brief + ".missing", timeout="10")[0], 2)

    def test_health_reviewer_has_no_work_file_to_wait_for(self):
        self.write(self.work, "STATUS: DONE\n", T0 + 10)
        self.assertEqual(self.run_it(role="health-reviewer", timeout="10"), (2, ""))


class SeveralFiles(Files):
    def setUp(self):
        super().setUp()
        folder = os.path.dirname(self.work)
        self.a, self.b, self.brief_a, self.brief_b = (os.path.join(folder, name) for name in (
            "unit-core-r1.md", "unit-api-r1.md", "unit-core-r1.brief.md", "unit-api-r1.brief.md"))
        self.write(self.brief_a, "Task: unit (first read)\n", T0)
        self.write(self.brief_b, "Task: unit (first read)\n", T0 + 20)

    def run_wait(self, *args, briefs=None, timeout="0.3"):
        briefs = [arg for brief in briefs or [self.brief] for arg in ("--brief", brief)]
        out = subprocess.run([sys.executable, "-B", SCRIPT, *args, *briefs, "--role", "explorer",
                              "--timeout", timeout, "--interval", "0.05"], capture_output=True, text=True, timeout=20)
        return out.returncode, out.stdout.splitlines()

    def test_waits_for_every_work_file(self):
        both = ("--work", self.a, "--work", self.b)
        self.write(self.a, "STATUS: DONE\n", T0 + 30)
        self.assertEqual(self.run_wait(*both), (1, [self.a + " STATUS: DONE", self.b + " no work file yet"]))
        self.write(self.b, "STATUS: RUNNING\n", T0 + 30)
        self.assertEqual(self.run_wait(*both), (1, [self.a + " STATUS: DONE", self.b + " still running"]))
        self.write(self.b, "STATUS: PARTIAL\n", T0 + 30)
        self.assertEqual(self.run_wait(*both, timeout="10"),
                         (0, [self.a + " STATUS: DONE", self.b + " STATUS: PARTIAL"]))

    def test_ends_when_the_last_file_is_finished(self):
        self.write(self.a, "STATUS: DONE\n", T0 + 30)
        timer = threading.Timer(0.4, self.write, (self.b, "STATUS: DONE\n", T0 + 30))
        timer.start()
        self.addCleanup(timer.cancel)
        started = time.monotonic()
        self.assertEqual(self.run_wait("--work", self.a, "--work", self.b, timeout="10")[0], 0)
        self.assertLess(time.monotonic() - started, 8)

    def test_a_malformed_file_among_them_exits_2(self):
        self.write(self.a, "## Findings\n", T0 + 30)
        for text in ("STATUS: DONE\n", "STATUS: RUNNING\n"):
            self.write(self.b, text, T0 + 30)
            code, lines = self.run_wait("--work", self.a, "--work", self.b)
            self.assertEqual((code, len(lines)), (2, 2))
            self.assertIn("no STATUS", lines[0])

    def test_each_file_is_measured_against_its_own_brief(self):
        both = ("--work", self.a, "--work", self.b)
        for path in (self.a, self.b):
            self.write(path, "STATUS: DONE\n", T0 + 10)
        self.assertEqual(self.run_wait(*both)[0], 0)
        code, lines = self.run_wait(*both, briefs=[self.brief_a, self.brief_b])
        self.assertEqual((code, lines[0]), (1, self.a + " STATUS: DONE"))
        self.assertIn("stale", lines[1])

    def test_briefs_that_do_not_pair_up_exit_2_at_once(self):
        for work in (("--work", self.a), ("--work", self.a, "--work", self.b, "--work", self.work)):
            self.assertEqual(self.run_wait(*work, briefs=[self.brief_a, self.brief_b], timeout="10"), (2, []))


if __name__ == "__main__":
    unittest.main()
