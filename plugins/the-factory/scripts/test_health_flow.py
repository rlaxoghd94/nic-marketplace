"""Acceptance tests: the flow of one health check, from the plan to the published result, and the removal of old
records (R4-AC1..AC3, R5-AC1, R5-AC2, R5-AC7, R5-AC8, R5-AC11, R5-AC12, R5-AC14, R7-AC1, R7-AC2, R8-AC2..AC4,
R10-AC3, R10-AC5..AC7).

    python3 -m unittest discover -s scripts -p 'test_health_flow.py' -v
"""
import hashlib
import importlib
import json
import os
import unittest
from html.parser import HTMLParser
from unittest import mock

import health_fixture

health_fixture.guard()

REPO = "alpha-svc"
PART_CHARS = 20000
PYPROJECT = '[project]\nname = "demo"\n'
# What `start` removes for REPO, as paths from the home.
OLD_RECORDS = [".the-factory/health/alpha-svc/map.md", ".the-factory/health/alpha-svc/units",
               ".the-factory/health/alpha-svc/lock", ".the-factory/work/health-alpha-svc", ".the-factory/HEALTH.md"]
REQUIRED_KEYS = ("path", "line", "symbol", "rule", "severity", "title", "evidence", "impact", "fix", "test", "dep")


def lines_of(count):
    """`count` source lines of 39 characters each (40 bytes with the newline), all different."""
    return ['v%04d = "%s"' % (n, "x" * 29) for n in range(count)]


class Element(HTMLParser):
    """The attributes of every element with id == wanted."""

    def __init__(self, wanted, document):
        super().__init__()
        self.wanted, self.found = wanted, []
        self.feed(document)

    def handle_starttag(self, tag, attrs):
        if dict(attrs).get("id") == self.wanted:
            self.found.append(dict(attrs))


class Flow(health_fixture.HealthCase):
    # -- helpers ------------------------------------------------------------------------------------------------

    def step(self, repo):
        """`next --slots 9` with a quiet machine."""
        parallel = importlib.import_module("parallel")
        with mock.patch.object(parallel, "sample", lambda *a, **k: (0.2, 50)):
            return self.ok(self.main("next", "--slots", "9", repo=repo))

    def started(self, repo):
        """plan, start and the first next. Returns (run, tasks handed out)."""
        planned = self.ok(self.main("plan", repo=repo))
        self.ok(self.main("start", planned["run"], repo=repo))
        return planned["run"], self.step(repo)["tasks"]

    def review_of(self, tasks, area):
        found = [t for t in tasks if (t["area"], t["mode"]) == (area, "review")]
        self.assertEqual(len(found), 1, "one review of %r expected among %r" % (area, tasks))
        return found[0]["task"]

    def at(self, *path):
        return os.path.join(self.records(REPO), *path)

    def digest(self, *path):
        with open(self.at(*path), "rb") as stream:
            return hashlib.sha256(stream.read()).hexdigest()

    def element(self, report, key):
        """The attributes of the elements with id `key` in the report file `report`."""
        with open(self.at(report), encoding="utf-8") as stream:
            return Element(key, stream.read()).found

    def finding_in(self, area, decision="confirm"):
        """An `answer` for complete(): one finding in the review of `area`, `decision` on it when challenged."""
        candidates = []

        def answer(shown):
            if shown["mode"] == "challenge":
                candidates.extend(c["id"] for c in shown["candidates"])
                return {"decision": decision}
            if shown["mode"] == "review" and shown["area"] == area:
                return {"issues": [{}]}
            return {}

        return answer, candidates

    # -- R4: only what changed is reviewed again ----------------------------------------------------------------

    def test_r4_ac1_nothing_changed_hands_out_nothing(self):
        repo = self.make_repo(REPO)
        self.complete(repo)
        before = health_fixture.tree(self.at("work"))
        planned = self.ok(self.hk("plan", repo=repo))
        self.assertIs(planned["unchanged"], True, planned)
        self.assertEqual(planned["status"], "complete")
        self.assertEqual(planned["tasks"], [])
        step = self.ok(self.hk("next", repo=repo))
        self.assertEqual(step["status"], "complete")
        self.assertFalse(step.get("tasks"))
        self.assertEqual(health_fixture.tree(self.at("work")), before)

    def test_r4_ac2_one_changed_file_brings_back_only_its_bundle(self):
        repo = self.make_repo(REPO, files={
            "pyproject.toml": PYPROJECT,
            "one/a.py": "def a(): return 1\n",
            "one/b.py": "def b(): return 2\n",
            "two/c.py": "def c(): return 3\n",
        })
        first = self.complete(repo)
        self.assertLessEqual({("one", "review"), ("two", "review")}, set(first["done"]))
        self.put(repo, "one/a.py", "def a(): return 10\n")
        second = self.complete(repo)
        self.assertEqual(second["done"], [("one", "review")])

    def test_r4_ac3_the_same_contract_does_not_spread_to_importers(self):
        repo = self.make_repo(REPO)
        self.complete(repo)
        self.put(repo, "lib/value.py", 'def read(): return "bye"\n')
        second = self.complete(repo)
        self.assertEqual(second["done"], [("lib", "review")])

    def test_r4_ac3_a_changed_contract_does_reach_importers(self):
        # The other half of the rule, without which "never spreads" would pass the test above.
        repo = self.make_repo(REPO)
        self.complete(repo)
        self.put(repo, "lib/value.py", 'def read(): return "bye"\n')
        second = self.complete(repo, answer=lambda shown: {"summary": {"call": "now raises"}}
                               if shown["area"] == "lib" and shown["mode"] == "review" else {})
        self.assertTrue([mode for area, mode in second["done"] if area == "app" and mode in ("review", "connect")],
                        second["done"])

    # -- R5: what a reviewer submits is validated ---------------------------------------------------------------

    def _rejected_submission(self, repo, task, data, mentions):
        before = self.digest("state.json")
        run = self.read_json(self.at("state.json"))["run"]
        result = self.hk("submit", task, repo=repo, stdin=json.dumps(data, ensure_ascii=False))
        self.assertNotEqual(result.code, 0, result.out)
        self.assertIn(mentions, result.err)
        self.assertEqual(self.digest("state.json"), before)
        self.assertFalse(os.path.exists(self.at("work", run, task + ".json")))

    def test_r5_ac1_a_finding_without_a_required_key_is_refused(self):
        repo = self.make_repo(REPO)
        _, tasks = self.started(repo)
        task = self.review_of(tasks, "lib")
        shown = self.show(task, repo)
        for key in ("severity",) + tuple(k for k in REQUIRED_KEYS if k != "severity"):
            with self.subTest(key):
                data = self.submission(shown, issues=[{}])
                del data["issues"][0][key]
                self._rejected_submission(repo, task, data, key)
        # The same submission with every key is taken, so the refusals above were about the missing key.
        data = self.submission(shown, issues=[{}])
        self.ok(self.hk("submit", task, repo=repo, stdin=json.dumps(data, ensure_ascii=False)))

    def test_r5_ac2_a_severity_outside_the_list_is_refused(self):
        repo = self.make_repo(REPO)
        _, tasks = self.started(repo)
        task = self.review_of(tasks, "lib")
        shown = self.show(task, repo)
        for severity in ("P0", "High", "info"):
            with self.subTest(severity):
                data = self.submission(shown, issues=[{"severity": severity}])
                self._rejected_submission(repo, task, data, "")
        for severity in ("critical", "high", "medium", "low"):
            with self.subTest(severity):
                data = self.submission(shown, issues=[{"severity": severity}])
                self.ok(self.hk("submit", task, repo=repo, stdin=json.dumps(data, ensure_ascii=False)))
                os.remove(self.at("work", self.read_json(self.at("state.json"))["run"], task + ".json"))

    def test_r5_ac7_the_author_cannot_confirm_the_challenge(self):
        repo = self.make_repo(REPO)
        _, tasks = self.started(repo)
        challenge = None
        for _ in range(20):
            challenge = next((t for t in tasks if t["mode"] == "challenge"), None)
            if challenge:
                break
            for job in tasks:
                if (job["area"], job["mode"]) == ("lib", "review"):
                    self.do_task(job["task"], repo, agent="A", issues=[{}])
                else:
                    self.do_task(job["task"], repo)
            tasks = self.step(repo)["tasks"]
        self.assertTrue(challenge, "no challenge was handed out")
        self.assertEqual(challenge["area"], "lib")
        task = challenge["task"]
        data = self.submission(self.show(task, repo))
        self.ok(self.hk("submit", task, repo=repo, stdin=json.dumps(data, ensure_ascii=False)))
        self.ok(self.hk("bind", task, "A", repo=repo))
        before = self.digest("state.json")
        result = self.hk("accept", task, "A", repo=repo)
        self.assertNotEqual(result.code, 0, result.out)
        self.assertEqual(self.digest("state.json"), before)
        # Another agent can, so the refusal above was about who wrote the finding.
        self.ok(self.main("release", task, "--discard", repo=repo))
        again = [t for t in self.step(repo)["tasks"] if t["mode"] == "challenge"]
        self.assertEqual(len(again), 1)
        self.do_task(again[0]["task"], repo, agent="B")

    def test_r5_ac8_a_rejected_finding_is_not_a_problem(self):
        repo = self.make_repo(REPO)
        answer, candidates = self.finding_in("lib", decision="reject")
        done = self.complete(repo, answer=answer)
        self.assertEqual(len(candidates), 1)
        key = candidates[0]
        published = self.read_json(self.at("runs", done["run"] + ".json"))
        self.assertEqual(published["rejected"], 1)
        self.assertNotIn(key, [i["id"] for i in published["issues"]])
        kept = [issue for bundle, ref in published["records"].items()
                for issue in self.read_json(self.at("bundles", bundle, ref + ".json"))["issues"]
                if issue["id"] == key]
        self.assertEqual([i["verdict"]["decision"] for i in kept], ["reject"])

    # -- R5: show in parts --------------------------------------------------------------------------------------

    def _shown_big(self, source_lines):
        """The review of a repository whose one source pkg/big.py is `source_lines`: (repo, task, shown)."""
        repo = self.make_repo(REPO, files={"pyproject.toml": PYPROJECT, "pkg/big.py": "\n".join(source_lines) + "\n"})
        _, tasks = self.started(repo)
        task = self.review_of(tasks, "pkg")
        return repo, task, self.show(task, repo, run=self.hk)

    def _records(self, parts):
        """The records of the parts of `show`, with `>> ` lines joined. Checks how each part is laid out (C4)."""
        records, current_file, cut = [], None, []
        for number, text in enumerate(parts, 1):
            self.assertLessEqual(len(text), PART_CHARS, "part %d" % number)
            lines = text[:-1].split("\n") if text.endswith("\n") else text.split("\n")
            self.assertEqual(lines[0], "part %d/%d" % (number, len(parts)))
            body = lines[1:]
            if number > 1 and body and body[0] == current_file:  # the FILE line written again
                body = body[1:]
            elif number > 1 and body and body[0].split(" ")[0].isdigit():
                self.assertIsNone(current_file, "part %d starts inside a file without its FILE line" % number)
            for at, line in enumerate(body):
                if line.startswith(">> "):
                    self.assertTrue(number > 1 and at == 0, "part %d: >> must follow the header" % number)
                    records[-1] += line[3:]
                    cut.append(number)
                    continue
                if line.startswith("FILE "):
                    current_file = line
                records.append(line)
        self.assertTrue(records[-1].startswith("receipt "), records[-1][:80])
        return records, cut

    def _source(self, records):
        """[(line number, text)] in the order shown."""
        return [(int(r.split(" ", 1)[0]), json.loads(r.split(" ", 1)[1])) for r in records
                if r.split(" ", 1)[0].isdigit()]

    def test_r5_ac11_a_big_bundle_comes_in_parts_and_loses_no_line(self):
        source = lines_of(900)  # exactly 36,000 bytes
        self.assertEqual(len("\n".join(source) + "\n"), 36000)
        repo, task, shown = self._shown_big(source)
        parts = shown["parts"]
        self.assertGreater(len(parts), 1)
        first = self.hk("show", task, "--part", "1", repo=repo)
        self.assertEqual((first.code, first.out), (0, parts[0]), first.err)
        records, _ = self._records(parts)
        self.assertEqual(self._source(records), list(enumerate(source, 1)))
        beyond = self.hk("show", task, "--part", str(len(parts) + 1), repo=repo)
        self.assertNotEqual(beyond.code, 0)

    def test_r5_ac12_a_small_bundle_is_one_part(self):
        source = lines_of(25)  # 1,000 bytes
        repo, task, shown = self._shown_big(source)
        self.assertEqual(shown["parts"][0].split("\n")[0], "part 1/1")
        self.assertEqual(len(shown["parts"]), 1)
        second = self.hk("show", task, "--part", "2", repo=repo)
        self.assertNotEqual(second.code, 0, second.out)

    def _long_line(self, long):
        source = ["a = 1", "b = 2", long, "c = 3", "d = 4"]
        _, _, shown = self._shown_big(source)
        records, cut = self._records(shown["parts"])
        self.assertTrue(cut, "no part continues the long line with >> ")
        # The first piece of the record is the last line of the part before the first continuation.
        last_line = shown["parts"][cut[0] - 2].rstrip("\n").split("\n")[-1]
        self.assertTrue(last_line.startswith("3 "), last_line[:80])
        self.assertEqual(self._source(records), list(enumerate(source, 1)))
        return shown["parts"]

    def test_r5_ac14_a_line_longer_than_a_part_is_carried_over(self):
        long = 'z = "%s"' % "".join("k%04d" % n for n in range(5000))[:24994]
        self.assertEqual(len(long), 25000)
        self._long_line(long)

    def test_r5_ac14_a_line_carried_over_several_parts_and_cut_in_escapes(self):
        # Every character of the comment is escaped in the record, which makes it about 60,000 characters long.
        long = "# " + '\\"' * 15000
        self.assertGreaterEqual(len(self._long_line(long)), 4)

    # -- R7: tools ----------------------------------------------------------------------------------------------

    def _ruff_repo(self):
        files = dict(health_fixture.FILES, **{"pyproject.toml": PYPROJECT + "\n[tool.ruff]\nline-length = 100\n"})
        return self.make_repo(REPO, files=files)

    def _ruff_results(self, repo):
        planned = self.ok(self.main("plan", repo=repo))
        self.ok(self.main("start", planned["run"], repo=repo))
        return [r for r in self.read_json(self.at("tools.json"))["results"] if r["command"] == "ruff check ."]

    def test_r7_ac1_the_result_of_a_detected_command_is_recorded(self):
        repo = self._ruff_repo()
        checks = importlib.import_module("checks")
        with mock.patch.object(checks, "execute", lambda *a, **k: ("failed", "exit 1")):
            results = self._ruff_results(repo)
        self.assertEqual([r["status"] for r in results], ["failed"])

    def test_r7_ac2_running_a_tool_leaves_the_repository_alone(self):
        repo = self._ruff_repo()
        checks = importlib.import_module("checks")
        proof = os.path.join(self.tmp, "ruff-ran")
        fake = self.put(self.tmp, "fakebin/ruff", '#!/bin/sh\n: > made-by-ruff\npwd > "%s"\nexit 0\n' % proof)
        os.chmod(fake, 0o755)
        path = os.path.dirname(fake) + os.pathsep + os.environ["PATH"]
        with mock.patch.dict(os.environ, {"PATH": path}), \
                mock.patch.object(checks, "isolation", lambda *a, **k: ["/usr/bin/env"]):
            results = self._ruff_results(repo)
        self.assertEqual([r["status"] for r in results], ["passed"], results)
        self.assertTrue(os.path.exists(proof), "the fake ruff did not run")
        self.assertEqual(self.git(repo, "status", "--porcelain", "--ignored"), "")
        self.assertEqual([p for p in health_fixture.tree(repo) if p.endswith("made-by-ruff")], [])

    # -- R8: consent numbers, ignore, resume --------------------------------------------------------------------

    def test_r8_ac2_the_first_plan_has_the_numbers_to_consent_to(self):
        repo = self.make_repo(REPO)  # three files in three bundles; app imports lib
        planned = self.ok(self.hk("plan", repo=repo))
        self.assertEqual((planned["bundles"], planned["files"], planned["links"]), (3, 3, 1), planned)
        estimate = planned["estimate"]
        low, high = estimate["usd_estimate"]
        self.assertLessEqual(low, high)
        prices = importlib.import_module("usage").PRICES
        model = next(name for name in prices if name.startswith("claude-sonnet-"))
        self.assertEqual(estimate["model"], model)
        self.assertIn(model, estimate["assumption"])
        self.assertIn("청구", estimate["assumption"])  # an estimate, not a bill
        # The carried-over formula at that model's input (first) and output (last) price per million tokens.
        price_in, price_out = prices[model][0], prices[model][-1]
        tokens, output = estimate["input_tokens"], estimate["output_tokens"]
        self.assertAlmostEqual(low, (tokens * price_in + output * price_out) / 1e6, delta=0.0051)
        upper = tokens + planned["reviews"] * 6000
        self.assertAlmostEqual(high, 2 * (upper * price_in + output * price_out) / 1e6, delta=0.0051)

    def test_r8_ac3_an_ignored_finding_stays_ignored(self):
        repo = self.make_repo(REPO)
        answer, candidates = self.finding_in("lib")
        self.complete(repo, answer=answer)
        key = candidates[0]
        self.ok(self.hk("ignore", key, "사유", repo=repo))
        self.put(repo, "lib/value.py", 'def read(): return "hello"\nEXTRA = 1\n')
        answer, again = self.finding_in("lib")
        second = self.complete(repo, answer=answer)
        self.assertEqual(again, [key], "the same finding was not raised again")
        published = self.read_json(self.at("runs", second["run"] + ".json"))
        self.assertIn(key, [i["id"] for i in published["issues"]])
        self.assertIn(key, published["ignored"])
        # The plain report may leave an ignored finding out, but must not show it as anything else.
        self.assertLessEqual({e["data-status"] for e in self.element("report.html", key)}, {"ignored"})
        self.ok(self.hk("report", "html", "--status", "all", repo=repo))
        self.assertEqual([e["data-status"] for e in self.element("selection.html", key)], ["ignored"])
        self.ok(self.hk("restore", key, repo=repo))
        self.assertEqual([e["data-status"] for e in self.element("report.html", key)], ["open"])

    def test_r8_ac4_an_interrupted_check_goes_on(self):
        repo = self.make_repo(REPO)
        run, tasks = self.started(repo)
        self.assertGreaterEqual(len(tasks), 2, tasks)
        finished, held = tasks[0], tasks[1:]
        self.do_task(finished["task"], repo)
        resumed = self.ok(self.hk("plan", repo=repo))
        self.assertEqual(resumed["run"], run)
        self.assertIs(resumed["unchanged"], False)
        later = []
        for job in held:
            self.do_task(job["task"], repo)
        for _ in range(20):
            step = self.step(repo)
            if step["status"] == "complete":
                break
            self.assertTrue(step["tasks"], step)
            for job in step["tasks"]:
                later.append((job["area"], job["mode"]))
                self.do_task(job["task"], repo)
        self.assertEqual(step["status"], "complete")
        self.assertEqual(step["run"], run)
        self.assertNotIn((finished["area"], finished["mode"]), later)
        events = self.read_json(self.at("runs", run + ".json"))["events"]
        self.assertEqual(len([e for e in events if (e["area"], e["mode"]) == (finished["area"], finished["mode"])]), 1)

    # -- R10: records of the old form ---------------------------------------------------------------------------

    def _plan_with_stderr(self, repo):
        result = self.hk("plan", repo=repo)
        return self.ok(result), result.err

    def _old_home(self):
        """A home with everything the check before this one left for REPO, plus records of another repository.
        Returns (repo, {path from the home: absolute path} of the four things a person may have written,
        the files of the other repository)."""
        repo = self.make_repo(REPO)
        health = ".the-factory/health/%s/" % REPO
        self.put(self.home, health + "state.json", '{"version": 1}\n')
        kept = {name: self.put(self.home, name, "old %s\n" % name) for name in (
            health + "map.md", health + "units/x.md", ".the-factory/work/health-alpha-svc/brief.md",
            ".the-factory/HEALTH.md")}
        self.put(self.home, health + "lock", "")
        others = [self.put(self.home, ".the-factory/work/health-beta-svc/brief.md", "old\n"),
                  self.put(self.home, ".the-factory/health/beta-svc/map.md", "old\n")]
        return repo, kept, others

    def _hashes(self, paths):
        found = {}
        for name, path in paths.items():
            self.assertTrue(os.path.isfile(path), "gone: " + name)
            with open(path, "rb") as stream:
                found[name] = hashlib.sha256(stream.read()).hexdigest()
        return found

    def _said(self, err):
        """The lines the tool said on stderr."""
        return [line for line in err.splitlines() if line.startswith("Health Keeper \u00b7 ")]

    def _one_line_naming_the_old_records(self, err):
        naming = [line for line in err.splitlines() if all(path in line for path in OLD_RECORDS)]
        self.assertEqual(len(naming), 1, "one line naming all of %r expected: %r" % (OLD_RECORDS, err))
        self.assertEqual(self._said(err), naming, err)
        return naming[0]

    def test_r10_ac5_plan_keeps_old_records_and_announces(self):
        repo, kept, others = self._old_home()
        before = self._hashes(kept)
        for attempt in (1, 2):  # planning again, without a start, changes nothing
            with self.subTest(plan=attempt):
                planned, err = self._plan_with_stderr(repo)
                self.assertEqual(self._hashes(kept), before)
                self.assertEqual((planned["reviews"], planned["bundles"]), (3, 3), planned)
                self.assertIs(planned["first"], True)
                self.assertEqual(sorted(planned.get("old_records", [])), sorted(OLD_RECORDS), planned)
                line = self._one_line_naming_the_old_records(err)
                self.assertRegex(line.split(": ", 1)[0], "[\uac00-\ud7a3]")  # the words are in the home's language
        for path in others:
            self.assertTrue(os.path.exists(path), path)

    def test_r10_ac5_a_failed_plan_keeps_the_old_records(self):
        repo, kept, _ = self._old_home()
        self.put(self.home, ".the-factory/health/%s/project.json" % REPO, "not json\n")
        kept["state.json"] = self.at("state.json")
        before = self._hashes(kept)
        result = self.hk("plan", repo=repo)
        self.assertNotEqual(result.code, 0, result.out)
        self.assertEqual(self._hashes(kept), before)
        self.assertTrue(os.path.lexists(self.at("lock")))

    def test_r10_ac6_start_removes_old_records_and_says_so(self):
        repo, _, others = self._old_home()
        planned = self.ok(self.hk("plan", repo=repo))
        result = self.hk("start", planned["run"], repo=repo)
        started = self.ok(result)
        for path in OLD_RECORDS:
            self.assertFalse(os.path.lexists(os.path.join(self.home, path)), path)
        self.assertIn("snapshot", self.read_json(self.at("state.json")))
        self.assertEqual(sorted(started.get("removed", [])), sorted(OLD_RECORDS), started)
        self._one_line_naming_the_old_records(result.err)
        for path in others:  # another repository's records are not this check's to remove
            self.assertTrue(os.path.isfile(path), path)

    def test_r10_ac6_a_refused_start_removes_nothing(self):
        repo, kept, _ = self._old_home()
        self.ok(self.hk("plan", repo=repo))
        before = self._hashes(kept)
        result = self.hk("start", "20000101T000000Z-00000000", repo=repo)
        self.assertEqual(result.code, 2, result.out)
        self.assertEqual(self._hashes(kept), before)

    def test_r10_ac7_without_old_records_nothing_is_announced(self):
        repo = self.make_repo(REPO)
        plan = self.hk("plan", repo=repo)
        planned = self.ok(plan)
        start = self.hk("start", planned["run"], repo=repo)
        started = self.ok(start)
        self.assertEqual(planned.get("old_records"), [], planned)
        self.assertEqual(started.get("removed"), [], started)
        for result in (plan, start):
            self.assertEqual(self._said(result.err), [], result.err)

    def test_r10_ac3_records_of_the_new_form_stay(self):
        repo = self.make_repo(REPO)
        answer, candidates = self.finding_in("lib")
        self.complete(repo, answer=answer)
        self.ok(self.hk("ignore", candidates[0], "사유", repo=repo))
        before = [health_fixture.tree(self.at(name)) for name in ("runs", "bundles")]
        ignored = self.digest("ignored.json")
        self.assertTrue(all(before))
        for change in (False, True):
            with self.subTest(changed=change):
                if change:
                    self.put(repo, "lib/value.py", 'def read(): return "bye"\n')
                planned, _ = self._plan_with_stderr(repo)
                self.assertEqual([health_fixture.tree(self.at(name)) for name in ("runs", "bundles")], before)
                self.assertEqual(self.digest("ignored.json"), ignored)


if __name__ == "__main__":
    unittest.main()
