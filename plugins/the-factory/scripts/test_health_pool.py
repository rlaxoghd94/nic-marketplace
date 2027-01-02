"""Slot allocation readings and the commands the launcher takes."""

from pathlib import Path
import subprocess
import sys
import threading
import time
import unittest
from unittest.mock import mock_open, patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
import health_fixture

health_fixture.guard()

import parallel


class Cli(unittest.TestCase):
    def test_cpu_ticks_and_busy_fraction(self):
        with patch("sys.platform", "linux"), patch("builtins.open", mock_open(read_data="cpu  1 2 3 4 5 6 7 8 9 10")):
            self.assertEqual(parallel.cpu_ticks(), (9, 36))
        with patch("sys.platform", "darwin"), patch("parallel.mac_host") as mac_host:

            def statistics(host, flavor, ticks, count):
                self.assertEqual(flavor, 3)
                ticks[:] = 1, 2, 3, 4
                return 0

            mac_host.return_value = 1, statistics
            self.assertEqual(parallel.cpu_ticks(), (3, 10))
        with patch("sys.platform", "other"), patch("os.getloadavg", return_value=(12, 0, 0)), patch(
            "os.cpu_count", return_value=8
        ):
            self.assertEqual(parallel.sample((0, 10), (75, 110))[0], 0.25)
            self.assertEqual(parallel.sample((75, 110), (75, 110), 0.25)[0], 0.25)
            self.assertEqual(parallel.sample((75, 110), (1, 2))[0], 1.5)
            self.assertEqual(parallel.sample()[0], 1.5)

    def test_there_is_no_pool_command(self):
        command = ["sh", health_fixture.LAUNCHER, "pool", "x"]
        result = subprocess.run(command, capture_output=True, text=True, timeout=60)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("invalid choice: 'pool'", result.stderr)


class Budget(unittest.TestCase):
    def test_limits(self):
        def state(limit, freed=True):
            return {"parallelism": {"limit": limit}, "slot_freed": freed}

        for before, slots, sample, expected in [
            ({}, 9, (0.2, 50), (6, "steady")),
            ({}, 4, (0.2, 50), (4, "steady")),
            (state(8), 50, (0.2, 50), (9, "grow")),
            (state(9), 50, (0.2, 50), (9, "steady")),
            (state(6, freed=False), 9, (0.2, 50), (6, "steady")),
            (state(6), 9, (0.70, 50), (6, "steady")),
            (state(6), 9, (0.69, 20), (7, "grow")),
            (state(6), 9, (0.2, 19), (6, "steady")),
            (state(0), 9, (0.2, 50), (1, "recover")),
            (state(6), 9, (None, 50), (1, "unknown")),
            (state(6), 9, (None, 5), (0, "memory-critical")),
            (state(6), 9, (0.90, 50), (1, "cpu-busy")),
        ]:
            with self.subTest(before=before, slots=slots, sample=sample):
                decision = parallel.budget(before, slots, sample)
                self.assertEqual((decision["limit"], decision["reason"]), expected)


class Waiting(health_fixture.HealthCase):
    def setUp(self):
        super().setUp()
        for name, value in (("parallel.sample", lambda: (0.2, 50)), ("checks.collect", lambda mapping, run: [])):
            patcher = patch(name, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        self.repo = self.make_repo("alpha-svc")
        self.ok(self.main("start", self.ok(self.main("plan", repo=self.repo))["run"], repo=self.repo))

    def step(self, slots):
        return self.ok(self.main("next", "--slots", str(slots), repo=self.repo))

    def test_what_can_never_be_submitted_is_refused(self):
        task = self.step(1)["tasks"][0]["task"]
        queue = self.read_json(self.records("alpha-svc"), "state.json")["queue"]
        waiting = next(t for t in queue if t != task)
        with patch("time.sleep", side_effect=AssertionError("it waited")):
            for args in (["nosuchtask"], [task, waiting], *([task, "--timeout", s] for s in ("0", "-1", "nan", "1800"))):
                with self.subTest(args=args):
                    result = self.main("wait", *args, repo=self.repo)
                    self.assertEqual((result.code, result.out), (2, ""))
                    self.assertTrue(result.err.strip())

    def test_an_accepted_task_counts_as_submitted(self):
        task = self.step(1)["tasks"][0]["task"]
        self.do_task(task, self.repo)
        self.assertEqual(self.ok(self.main("wait", task, task, repo=self.repo)), {"submitted": [task], "pending": []})

    def test_a_submission_during_the_wait_ends_it(self):
        task = self.step(1)["tasks"][0]["task"]
        results = []
        began = time.monotonic()
        waiter = threading.Thread(
            target=lambda: results.append(self.hk("wait", task, "--timeout", "60", repo=self.repo))
        )
        waiter.start()
        try:
            time.sleep(1)  # the wait is on; it must not keep the commands of `do_task` out
            self.do_task(task, self.repo)
        finally:
            waiter.join()
        self.assertEqual(results[0].code, 0, results[0].err)
        self.assertLess(time.monotonic() - began, 30)

    def test_the_last_lease_to_expire_ends_the_check_in_the_same_next(self):
        now = [1_800_000_000]
        with patch("parallel.clock", lambda: now[0]):
            self.assertEqual(len(self.step(9)["tasks"]), 2)
            now[0] += 1800
            self.assertEqual(len(self.step(9)["tasks"]), 2)
            now[0] += 1800
            (last,) = self.step(9)["tasks"]  # app, whose import was given up
            self.assertEqual(last["area"], "app")
            now[0] += 1800
            self.step(9)
            now[0] += 1800
            self.assertEqual(self.step(9)["status"], "complete")


if __name__ == "__main__":
    unittest.main()
