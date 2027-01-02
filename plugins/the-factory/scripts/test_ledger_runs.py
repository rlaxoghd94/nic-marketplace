"""Acceptance tests for `ledger.py return|gate|merge|retry`. Each test builds a factory home with one real
git repository, prepares cards through the command line and writes the work files and commits itself.

Run: python3 -m unittest discover -s scripts -p 'test_*.py'
"""
import json
import os
import re
import subprocess
import sys
import tempfile
import time
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
SCRIPT = os.path.join(HERE, "ledger.py")
CHECK = os.path.join(HERE, "check.py")

TOPIC = "t"
BRANCH = "factory/t"

PROJECT = (
    "# Project profile\n\nlanguage: en\n\n## Repos\n\n"
    "| repo | path | default-branch | format | lint | test | build | test-paths |\n"
    "| --- | --- | --- | --- | --- | --- | --- | --- |\n"
    "| api | api | main | UNKNOWN | UNKNOWN | make test | UNKNOWN | test/** |\n")

SPEC = (
    "# Spec: t\n\nstatus: confirmed\n\n## Goal\n\nG.\n\n## Requirements\n\n### R1 First\n\n"
    "- R1-AC1: one — verify (api): `make test` -> ok\n\n## Open questions\n")

COMMON = ("time", "topic", "card", "event", "from", "to", "actor", "reason")
TIME = re.compile(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\.\d{3}Z")
COLUMNS = ["id", "repo", "reqs", "agent", "model/effort", "owns", "after", "parallel", "status", "merged", "work"]


def sh(cwd, *args):
    return subprocess.run(args, cwd=cwd, capture_output=True, text=True, check=True).stdout.strip()


def git(repo, *args):
    return sh(repo, "git", "-c", "user.name=t", "-c", "user.email=t@example.invalid", *args)


def put(path, text):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        f.write(text)


def get(path):
    with open(path, "rb") as f:
        return f.read()


class Home(unittest.TestCase):
    """A workspace home with one repository `api` on factory/t and a new-format topic `t`."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = os.path.realpath(tmp.name)
        self.repo = os.path.join(self.home, "api")
        os.makedirs(self.repo)
        sh(self.repo, "git", "init", "-q", "-b", "main")
        self.base = self.commit("a.txt", "one\n")
        sh(self.repo, "git", "switch", "-q", "-c", BRANCH)
        self.head = self.commit("a.txt", "two\n")
        put(os.path.join(self.home, ".the-factory", "PROJECT.md"), PROJECT)
        self.topic = os.path.join(self.home, ".the-factory", TOPIC)
        self.ok("init")
        put(os.path.join(self.topic, "spec.md"), SPEC)
        os.makedirs(os.path.join(self.topic, "work"), exist_ok=True)
        self.ok("repo", "api", "--branch", BRANCH, "--base", self.base)

    # ---- git ----

    def commit(self, name, text, repo=None):
        repo = repo or self.repo
        put(os.path.join(repo, name), text)
        git(repo, "add", "--", name)
        git(repo, "commit", "-q", "-m", "change " + name)
        return sh(repo, "git", "rev-parse", "HEAD")

    # ---- the command line ----

    def cli(self, command, *args):
        return subprocess.run([sys.executable, "-B", SCRIPT, command, self.home, TOPIC] + list(args),
                              capture_output=True, text=True, timeout=60)

    def ok(self, command, *args):
        out = self.cli(command, *args)
        self.assertEqual(out.returncode, 0, "%s %s: %s%s" % (command, args, out.stdout, out.stderr))
        return out.stdout.strip()

    def last_line(self, out):
        return (out.strip().splitlines() or [""])[-1]

    def snapshot(self):
        return get(os.path.join(self.topic, "events.jsonl")), get(os.path.join(self.topic, "STATE.md"))

    def refused(self, command, *args):
        before = self.snapshot()
        out = self.cli(command, *args)
        what = "%s %s: exit %d, %r %r" % (command, args, out.returncode, out.stdout, out.stderr)
        self.assertEqual(out.returncode, 1, what)
        self.assertEqual(len(out.stdout.strip().splitlines()), 1, what)
        self.assertEqual(out.stderr, "", what)
        self.assertEqual(self.snapshot(), before, what)

    # ---- what a user reads ----

    def events(self, name=None, card=None):
        text = get(os.path.join(self.topic, "events.jsonl")).decode("utf-8")
        found = [json.loads(line) for line in text.split("\n") if line]
        return [e for e in found
                if (name is None or e["event"] == name) and (card is None or e["card"] == card)]

    def last(self, name, card):
        found = self.events(name, card)
        self.assertTrue(found, "no %s event for %s" % (name, card))
        return found[-1]

    def card(self, cid):
        found = {c["id"]: c for c in json.loads(self.ok("cards", "--json"))}
        self.assertIn(cid, found)
        return found[cid]

    def state_text(self):
        return get(os.path.join(self.topic, "STATE.md")).decode("utf-8")

    def task_table(self):
        """(header cells, {id: {column: cell}}) of STATE.md's Tasks table."""
        lines = self.state_text().split("## Tasks", 1)[1].split("<!--")[0].splitlines()
        rows = [[c.strip() for c in line.strip()[1:-1].split("|")] for line in lines if line.startswith("|")]
        return rows[0], {r[0]: dict(zip(rows[0], r)) for r in rows[2:]}

    # ---- preparing cards and runs ----

    def task(self, tid, *extra):
        self.ok("task", tid, "--repo", "api", "--reqs", "R1-AC1", "--role", "implementer",
                "--owns", "src/%s/**" % tid, *extra)

    def process(self, role, *extra):
        return self.ok("card", "--role", role, *extra)

    def work_path(self, cid, role):
        return os.path.join(self.topic, "work", "%s-%s.md" % (cid, role))

    def brief_path(self, cid, role):
        return os.path.join(self.topic, "work", "%s-%s.brief.md" % (cid, role))

    def write_run(self, cid, role, text, brief="Brief.\n", age=10):
        """Brief, then the work file `age` seconds newer than it. `text` None leaves no work file."""
        work, brief_file = self.work_path(cid, role), self.brief_path(cid, role)
        put(brief_file, brief)
        now = time.time()
        os.utime(brief_file, (now - 100, now - 100))
        if text is not None:
            put(work, text)
            os.utime(work, (now - 100 + age, now - 100 + age))
        elif os.path.exists(work):
            os.remove(work)
        return work, brief_file

    def returns(self, cid, role, text, **kw):
        """`return` for a card that is already running. Returns the last line of standard output."""
        work, brief = self.write_run(cid, role, text, **kw)
        return self.last_line(self.ok("return", cid, "--work", work, "--brief", brief))

    def run_card(self, cid, role, text, **kw):
        self.ok("start", cid)
        return self.returns(cid, role, text, **kw)

    def done_run(self, tid):
        """start -> a commit inside `owns` -> return DONE. Returns the HEAD from before the start."""
        since = sh(self.repo, "git", "rev-parse", "HEAD")
        self.ok("start", tid)
        self.commit("src/%s/code.py" % tid, "x = %d\n" % len(self.events()))
        self.returns(tid, "implementer", "STATUS: DONE\n")
        return since

    def stray_run(self, tid, name="outside.py"):
        """Like done_run, but the commit touches a file the task does not own."""
        since = sh(self.repo, "git", "rev-parse", "HEAD")
        self.ok("start", tid)
        self.commit(name, "x = %d\n" % len(self.events()))
        self.returns(tid, "implementer", "STATUS: DONE\n")
        return since

    def finish(self, tid):
        since = self.done_run(tid)
        self.ok("gate", tid, "--since", since)
        commit = sh(self.repo, "git", "rev-parse", "HEAD")
        self.ok("merge", tid, "--commit", commit)
        return commit

    # ---- work files of the process roles ----

    def verifier_text(self, verdict="PASS", ranges=True):
        head = sh(self.repo, "git", "rev-parse", BRANCH)
        text = "STATUS: %s\n" % verdict
        if ranges:
            text += "Ranges: api %s..%s\n" % (self.base[:7], head[:7])
        return text + ("## Acceptance criteria\n\n| AC | repo | verdict | evidence |\n| --- | --- | --- | --- |\n"
                       "| R1-AC1 | api | %s | `make test` -> seen |\n" % verdict)

    def ui_text(self, drop=()):
        head = sh(self.repo, "git", "rev-parse", BRANCH)
        rows = "".join("| U%d check | PASS | 2 pages at 390 |\n" % i for i in range(1, 11) if i not in drop)
        return ("STATUS: PASS\nRanges: api %s..%s\n## Checks\n| check | verdict | evidence |\n| --- | --- | --- |\n"
                "%s## Findings\n## Looks\nnone\n" % (self.base[:7], head[:7], rows))

    def gate_first_line(self, *args):
        out = subprocess.run([sys.executable, "-B", CHECK, self.home, TOPIC] + list(args),
                             capture_output=True, text=True, timeout=60)
        self.assertEqual(out.returncode, 1, "the fixture must fail the gate: %s%s" % (out.stdout, out.stderr))
        return out.stdout.splitlines()[0]


class EventKeys(Home):
    def common(self, event, card):
        for key in COMMON:
            self.assertIn(key, event)
        self.assertRegex(event["time"], TIME)
        self.assertEqual(event["topic"], TOPIC)
        self.assertEqual(event["card"], card)
        self.assertEqual(event["actor"], "orchestrator")

    def test_R1_AC1_returned_gate_merged_retried_carry_their_keys(self):
        self.task("T1")
        since = self.stray_run("T1")
        returned = self.last("returned", "T1")
        self.common(returned, "T1")
        self.assertEqual((returned["from"], returned["to"]), ("running", "running"))
        self.assertEqual(returned["run"], 1)
        self.assertEqual(returned["status"], "DONE")
        self.assertEqual(returned["copy"].rstrip("/"), "runs/T1/1")

        self.assertEqual(self.cli("gate", "T1", "--since", since).returncode, 3)
        gate = self.last("gate", "T1")
        self.common(gate, "T1")
        self.assertEqual((gate["from"], gate["to"]), ("running", "problem"))
        self.assertIs(gate["passed"], False)
        self.assertIsInstance(gate["lines"], list)
        self.assertTrue(all(isinstance(line, str) for line in gate["lines"]))
        self.assertEqual(gate["since"], since)

        self.ok("retry", "T1", "--reason", "again")
        retried = self.last("retried", "T1")
        self.common(retried, "T1")
        self.assertEqual((retried["from"], retried["to"], retried["reason"]), ("problem", "ready", "again"))

        commit = self.finish("T1")
        merged = self.last("merged", "T1")
        self.common(merged, "T1")
        self.assertEqual((merged["from"], merged["to"]), ("running", "done"))
        self.assertEqual(merged["commit"], commit)


class Refusals(Home):
    def test_R1_AC4_return_on_a_card_that_is_not_running(self):
        self.task("T1")
        self.task("T2", "--after", "T1")
        for tid in ("T1", "T2"):                      # ready, waiting
            work, brief = self.write_run(tid, "implementer", "STATUS: DONE\n")
            self.refused("return", tid, "--work", work, "--brief", brief)
        self.run_card("T1", "implementer", "STATUS: BLOCKED\n")
        self.refused("return", "T1", "--work", self.work_path("T1", "implementer"))   # problem

    def test_R1_AC4_moves_that_are_not_in_the_table(self):
        self.task("T1")
        self.task("T2", "--after", "T1")
        self.refused("retry", "T1", "--reason", "r")      # ready
        self.refused("retry", "T2", "--reason", "r")      # waiting
        self.refused("start", "T2")
        self.refused("merge", "T1", "--commit", self.head)
        self.refused("gate", "T1", "--since", self.base)
        self.ok("start", "T1")
        self.refused("retry", "T1", "--reason", "r")      # running
        self.refused("start", "T1")

    def test_R1_AC4_done_card_stays_done(self):
        self.task("T1")
        commit = self.finish("T1")
        self.refused("start", "T1")
        self.refused("retire", "T1", "--reason", "r")
        self.refused("retry", "T1", "--reason", "r")
        self.refused("return", "T1", "--work", self.work_path("T1", "implementer"))
        self.refused("merge", "T1", "--commit", commit)

    def test_R1_AC4_card_that_does_not_exist(self):
        self.task("T1")
        work, brief = self.write_run("T9", "implementer", "STATUS: DONE\n")
        self.refused("return", "T9", "--work", work, "--brief", brief)
        self.refused("gate", "T9", "--since", self.base)
        self.refused("merge", "T9", "--commit", self.head)
        self.refused("retry", "T9", "--reason", "r")
        self.refused("start", "T9")


class Readiness(Home):
    def test_R2_AC2_merge_makes_the_waiting_card_ready(self):
        self.task("T1")
        self.task("T2", "--after", "T1")
        self.task("T3")
        self.task("T4", "--after", "T1,T3")
        self.assertEqual(self.card("T2")["state"], "waiting")
        self.assertEqual(self.events("ready"), [])
        self.finish("T1")
        self.assertEqual(self.card("T2")["state"], "ready")
        self.assertEqual(self.card("T4")["state"], "waiting")     # T3 is not done
        ready = self.events("ready")
        self.assertEqual([e["card"] for e in ready], ["T2"])
        self.assertEqual((ready[0]["from"], ready[0]["to"], ready[0]["actor"]), ("waiting", "ready", "ledger"))
        self.assertEqual(self.task_table()[1]["T2"]["status"], "ready")


class Failures(Home):
    def test_R2_AC4_third_failure_of_a_task_card_is_failed_and_stays_so(self):
        self.task("T1")

        self.assertEqual(self.run_card("T1", "implementer", "STATUS: BLOCKED\n"), "T1 problem")
        self.assertEqual(self.card("T1")["problems"], 1)
        self.ok("retry", "T1", "--reason", "first")

        since = self.stray_run("T1")                              # the second failure is a failed gate
        out = self.cli("gate", "T1", "--since", since)
        self.assertEqual((out.returncode, self.last_line(out.stdout)), (3, "T1 problem"), out.stdout + out.stderr)
        self.assertEqual(self.card("T1")["problems"], 2)
        self.ok("retry", "T1", "--reason", "second")
        self.ok("set", "attempt", "2")                            # a new attempt does not reset the count

        self.assertEqual(self.run_card("T1", "implementer", "STATUS: PARTIAL\n"), "T1 failed")
        self.assertEqual(self.last("returned", "T1")["to"], "failed")
        self.assertEqual(self.card("T1")["state"], "failed")
        self.assertEqual(self.card("T1")["problems"], 3)
        self.assertEqual(self.task_table()[1]["T1"]["status"], "failed")

        self.refused("start", "T1")
        self.refused("retry", "T1", "--reason", "")
        before = self.snapshot()
        self.assertIn(self.cli("retry", "T1").returncode, (1, 2))
        self.assertEqual(self.snapshot(), before)

        self.ok("retry", "T1", "--reason", "the human said go")
        self.assertEqual(self.card("T1")["state"], "ready")
        retried = self.last("retried", "T1")
        self.assertEqual((retried["from"], retried["reason"]), ("failed", "the human said go"))

        self.assertEqual(self.run_card("T1", "implementer", "STATUS: BLOCKED\n"), "T1 failed")
        self.assertEqual(self.card("T1")["problems"], 4)
        self.assertEqual(self.events("asked"), [])
        self.assertNotIn("needs-human", [e["to"] for e in self.events()])

    def test_R2_AC4_third_failure_through_the_gate_is_failed(self):
        self.task("T1")
        for reason in ("first", "second"):
            self.run_card("T1", "implementer", "STATUS: BLOCKED\n")
            self.ok("retry", "T1", "--reason", reason)
        since = self.stray_run("T1")
        out = self.cli("gate", "T1", "--since", since)
        self.assertEqual((out.returncode, self.last_line(out.stdout)), (3, "T1 failed"), out.stdout + out.stderr)
        gate = self.last("gate", "T1")
        self.assertEqual((gate["from"], gate["to"]), ("running", "failed"))

    def test_R2_AC4_missing_or_foreign_status_is_a_failure_but_no_result_is_not(self):
        self.task("T1")
        self.assertEqual(self.run_card("T1", "implementer", None), "T1 ready")
        self.assertEqual(self.card("T1")["problems"], 0)
        self.assertEqual(self.run_card("T1", "implementer", "no status here\n"), "T1 problem")
        self.ok("retry", "T1", "--reason", "r")
        self.assertEqual(self.run_card("T1", "implementer", "STATUS: PASS\n"), "T1 problem")
        self.assertEqual(self.card("T1")["problems"], 2)

    def test_R2_AC4_process_card_never_becomes_failed(self):
        cid = self.process("explorer")
        for n in (1, 2, 3):
            self.assertEqual(self.run_card(cid, "explorer", "STATUS: BLOCKED\n"), cid + " problem")
            self.assertEqual(self.card(cid)["problems"], n)
            if n < 3:
                self.ok("retry", cid, "--reason", "r")
        self.assertNotIn("failed", [e["to"] for e in self.events()])


class ProcessCards(Home):
    PREFIX = (("planner", "P"), ("verifier", "V"), ("simplifier", "S"), ("spec-critic", "C"), ("explorer", "E"),
              ("librarian", "L"), ("designer", "D"), ("risk-reviewer", "K"), ("ui-reviewer", "U"))

    def test_R3_AC1_ids_follow_the_role_letter(self):
        for role, letter in self.PREFIX:
            self.assertEqual(self.process(role), letter + "1", role)
        for role, letter in self.PREFIX:
            self.assertEqual(self.process(role), letter + "2", role)
        self.refused("task", "E1", "--repo", "api", "--reqs", "R1-AC1", "--role", "implementer", "--owns", "src/**")

    def test_R3_AC1_next_number_skips_ids_that_task_cards_use(self):
        self.task("V1")
        self.assertEqual(self.process("verifier"), "V2")

    def test_R3_AC1_retried_card_gets_the_next_run_and_a_done_one_a_new_card(self):
        self.assertEqual(self.process("verifier"), "V1")
        self.assertEqual(self.run_card("V1", "verifier", self.verifier_text(ranges=False)), "V1 problem")
        self.ok("retry", "V1", "--reason", "malformed")
        self.ok("start", "V1")
        self.assertEqual(self.last("started", "V1")["run"], 2)
        self.assertEqual(self.returns("V1", "verifier", self.verifier_text()), "V1 done")
        self.assertEqual(self.last("returned", "V1")["run"], 2)
        self.refused("start", "V1")
        self.assertEqual(self.process("verifier"), "V2")


class ProcessReturns(Home):
    def finished(self, cid, line, state):
        self.assertEqual(line, "%s %s" % (cid, state))
        self.assertEqual(self.card(cid)["state"], state)
        event = self.last("returned", cid)
        self.assertEqual((event["from"], event["to"]), ("running", state))

    def test_R3_AC5_verifier_that_passes_the_gate_is_done(self):
        cid = self.process("verifier")
        self.finished(cid, self.run_card(cid, "verifier", self.verifier_text()), "done")

    def test_R3_AC5_verifier_with_a_FAIL_verdict_is_done(self):
        cid = self.process("verifier")
        self.finished(cid, self.run_card(cid, "verifier", self.verifier_text("FAIL")), "done")

    def test_R3_AC5_malformed_verifier_file_is_a_problem_with_the_gate_line(self):
        cid = self.process("verifier")
        self.ok("start", cid)
        self.finished(cid, self.returns(cid, "verifier", self.verifier_text(ranges=False)), "problem")
        want = self.gate_first_line("verify", "--verifier", self.work_path(cid, "verifier"))
        self.assertEqual(self.last("returned", cid)["reason"], want)

    def test_R3_AC5_ui_reviewer_that_passes_the_gate_is_done(self):
        cid = self.process("ui-reviewer")
        self.finished(cid, self.run_card(cid, "ui-reviewer", self.ui_text()), "done")

    def test_R3_AC5_malformed_ui_reviewer_file_is_a_problem_with_the_gate_line(self):
        cid = self.process("ui-reviewer")
        self.ok("start", cid)
        self.finished(cid, self.returns(cid, "ui-reviewer", self.ui_text(drop=(4,))), "problem")
        self.assertEqual(self.last("returned", cid)["reason"], self.gate_first_line("ui"))

    def test_R3_AC5_simplifier_done_on_a_clean_tree_is_done(self):
        cid = self.process("simplifier", "--repo", "api")
        self.finished(cid, self.run_card(cid, "simplifier", "STATUS: DONE\n"), "done")

    def test_R3_AC5_simplifier_on_a_dirty_tree_is_a_problem(self):
        cid = self.process("simplifier", "--repo", "api")
        put(os.path.join(self.repo, "a.txt"), "edited, not committed\n")
        self.finished(cid, self.run_card(cid, "simplifier", "STATUS: DONE\n"), "problem")

    def test_R3_AC5_simplifier_that_is_not_DONE_is_a_problem(self):
        cid = self.process("simplifier", "--repo", "api")
        self.finished(cid, self.run_card(cid, "simplifier", "STATUS: PARTIAL\n"), "problem")

    def test_R3_AC5_simplifier_looks_at_the_tree_that_has_the_topic_branch(self):
        sh(self.repo, "git", "switch", "-q", "main")
        tree = os.path.join(self.home, "topic-tree")
        git(self.repo, "worktree", "add", "-q", tree, BRANCH)
        put(os.path.join(self.repo, "stray.txt"), "dirt in the registered path\n")
        cid = self.process("simplifier", "--repo", "api")
        self.finished(cid, self.run_card(cid, "simplifier", "STATUS: DONE\n"), "done")
        put(os.path.join(tree, "stray.txt"), "dirt in the topic's tree\n")
        cid = self.process("simplifier", "--repo", "api")
        self.finished(cid, self.run_card(cid, "simplifier", "STATUS: DONE\n"), "problem")

    def test_R3_AC5_other_roles_follow_their_own_end_statuses(self):
        for role, status, state in (("explorer", "DONE", "done"), ("explorer", "BLOCKED", "problem"),
                                    ("explorer", "PARTIAL", "problem"), ("planner", "DONE", "done"),
                                    ("planner", "SPEC-GAP", "done"), ("spec-critic", "DONE", "done"),
                                    ("spec-critic", "PASS", "problem"), ("librarian", "DONE", "done"),
                                    ("designer", "BLOCKED", "problem"), ("risk-reviewer", "DONE", "done")):
            with self.subTest(role=role, status=status):
                cid = self.process(role)
                self.finished(cid, self.run_card(cid, role, "STATUS: %s\n" % status), state)


class Copies(Home):
    def contents(self, rel):
        folder = os.path.join(self.topic, rel)
        return sorted(get(os.path.join(folder, n)) for n in os.listdir(folder))

    def test_R4_AC1_each_run_keeps_its_own_work_file_and_brief(self):
        self.task("T1")
        self.run_card("T1", "implementer", "STATUS: BLOCKED\nfirst run\n", brief="brief one\n")
        self.ok("retry", "T1", "--reason", "r")
        self.run_card("T1", "implementer", "STATUS: DONE\nsecond run\n", brief="brief two\n")
        self.assertEqual(self.contents("runs/T1/1"), sorted([b"STATUS: BLOCKED\nfirst run\n", b"brief one\n"]))
        self.assertEqual(self.contents("runs/T1/2"), sorted([b"STATUS: DONE\nsecond run\n", b"brief two\n"]))
        self.assertEqual([e["copy"].rstrip("/") for e in self.events("returned", "T1")], ["runs/T1/1", "runs/T1/2"])

    def no_result(self, work, brief):
        line = self.last_line(self.ok("return", "T1", "--work", work, "--brief", brief))
        self.assertEqual(line, "T1 ready")
        event = self.last("returned", "T1")
        self.assertEqual((event["from"], event["to"]), ("running", "ready"))
        self.assertEqual(event["status"], "")
        self.assertEqual(event["reason"], "작업 파일 없음")
        self.assertEqual(event["copy"].rstrip("/"), "runs/T1/1")
        self.assertEqual(self.contents("runs/T1/1"), [b"Brief.\n"])
        self.assertEqual(self.card("T1")["state"], "ready")

    def test_R4_AC2_no_work_file(self):
        self.task("T1")
        self.ok("start", "T1")
        self.no_result(*self.write_run("T1", "implementer", None))

    def test_R4_AC2_work_file_older_than_the_brief(self):
        self.task("T1")
        self.ok("start", "T1")
        self.no_result(*self.write_run("T1", "implementer", "STATUS: DONE\n", age=-10))

    def test_R4_AC2_work_file_as_old_as_the_brief(self):
        self.task("T1")
        self.ok("start", "T1")
        self.no_result(*self.write_run("T1", "implementer", "STATUS: DONE\n", age=0))

    def test_R4_AC2_work_file_without_a_STATUS_line(self):
        self.task("T1")
        self.assertEqual(self.run_card("T1", "implementer", "I did things.\n"), "T1 problem")
        event = self.last("returned", "T1")
        self.assertEqual((event["status"], event["to"]), ("", "problem"))
        self.assertEqual(event["copy"].rstrip("/"), "runs/T1/1")
        self.assertEqual(self.contents("runs/T1/1"), sorted([b"I did things.\n", b"Brief.\n"]))

    def test_R4_AC2_nothing_to_copy(self):
        self.task("T1")
        self.ok("start", "T1")
        self.ok("return", "T1", "--work", self.work_path("T1", "implementer"))
        event = self.last("returned", "T1")
        self.assertEqual((event["copy"], event["status"], event["to"], event["reason"]),
                         ("", "", "ready", "작업 파일 없음"))


class TaskGate(Home):
    def test_R5_AC1_passing_gate(self):
        self.task("T1")
        since = self.done_run("T1")
        out = self.cli("gate", "T1", "--since", since)
        self.assertEqual((out.returncode, self.last_line(out.stdout)), (0, "T1 running"), out.stdout + out.stderr)
        event = self.last("gate", "T1")
        self.assertIs(event["passed"], True)
        self.assertEqual((event["from"], event["to"]), ("running", "running"))
        self.assertEqual(event["since"], since)
        self.assertEqual(self.card("T1")["state"], "running")

    def test_R5_AC1_commit_outside_owns_fails_the_gate(self):
        self.task("T1")
        since = self.stray_run("T1", "lib/stray.py")
        out = self.cli("gate", "T1", "--since", since)
        self.assertEqual(out.returncode, 3, out.stdout + out.stderr)
        self.assertEqual(self.last_line(out.stdout), "T1 problem")
        self.assertIn("lib/stray.py", out.stdout)
        event = self.last("gate", "T1")
        self.assertIs(event["passed"], False)
        self.assertTrue(any("lib/stray.py" in line for line in event["lines"]), event["lines"])
        self.assertEqual(self.card("T1")["state"], "problem")

    def test_R5_AC1_fix_flag_reaches_the_gate(self):
        self.task("T1")
        since = self.done_run("T1")                   # DONE, but no root cause
        out = self.cli("gate", "T1", "--since", since, "--fix")
        self.assertEqual(out.returncode, 3, out.stdout + out.stderr)
        self.assertTrue(any("root cause" in line for line in self.last("gate", "T1")["lines"]))

    def test_R5_AC1_refused_without_a_return(self):
        self.task("T1")
        self.ok("start", "T1")
        self.commit("src/T1/code.py", "x = 1\n")
        put(self.work_path("T1", "implementer"), "STATUS: DONE\n")
        self.refused("gate", "T1", "--since", self.head)

    def test_R5_AC1_a_DONE_return_of_an_earlier_run_does_not_count(self):
        self.task("T1")
        since = self.stray_run("T1")
        self.assertEqual(self.cli("gate", "T1", "--since", since).returncode, 3)
        self.ok("retry", "T1", "--reason", "r")
        self.ok("start", "T1")
        self.refused("gate", "T1", "--since", since)


class Merge(Home):
    def gated(self, tid="T1"):
        self.task(tid)
        since = self.done_run(tid)
        self.ok("gate", tid, "--since", since)
        return sh(self.repo, "git", "rev-parse", "HEAD")

    def test_R5_AC2_refused_without_a_gate(self):
        self.task("T1")
        self.done_run("T1")
        self.refused("merge", "T1", "--commit", sh(self.repo, "git", "rev-parse", "HEAD"))

    def test_R5_AC2_a_passed_gate_of_an_earlier_run_does_not_count(self):
        self.task("T1")
        since = self.done_run("T1")
        self.ok("gate", "T1", "--since", since)
        head = sh(self.repo, "git", "rev-parse", "HEAD")
        self.assertEqual(self.cli("gate", "T1", "--since", head).returncode, 3)   # nothing committed since
        self.ok("retry", "T1", "--reason", "r")
        self.done_run("T1")
        self.refused("merge", "T1", "--commit", sh(self.repo, "git", "rev-parse", "HEAD"))

    def test_R5_AC2_commit_that_is_not_on_the_topic_branch(self):
        self.gated()
        git(self.repo, "switch", "-q", "-c", "elsewhere")
        other = self.commit("other.txt", "x\n")
        git(self.repo, "switch", "-q", BRANCH)
        self.refused("merge", "T1", "--commit", other)
        self.refused("merge", "T1", "--commit", "0" * 40)

    def test_R5_AC2_merge_after_a_passed_gate(self):
        commit = self.gated()
        self.ok("merge", "T1", "--commit", commit[:8])
        event = self.last("merged", "T1")
        self.assertEqual(event["commit"], commit)
        self.assertEqual(self.card("T1")["state"], "done")
        row = self.task_table()[1]["T1"]
        self.assertEqual((row["status"], row["merged"]), ("done", "yes"))

    def test_R5_AC2_worktree_task_is_merged_by_its_merge_commit(self):
        self.task("T1")
        tree = os.path.join(self.topic, "wt", "T1")
        git(self.repo, "worktree", "add", "-q", "-b", BRANCH + "--T1", tree, BRANCH)
        since = sh(self.repo, "git", "rev-parse", "HEAD")
        self.ok("start", "T1")
        own = self.commit("src/T1/code.py", "x = 1\n", repo=tree)
        self.returns("T1", "implementer", "STATUS: DONE\n")
        self.ok("gate", "T1", "--since", since)
        self.refused("merge", "T1", "--commit", own)          # not in the topic branch yet
        git(self.repo, "merge", "-q", "--no-ff", "-m", "merge T1", BRANCH + "--T1")
        merge_commit = sh(self.repo, "git", "rev-parse", "HEAD")
        self.ok("merge", "T1", "--commit", merge_commit)
        self.assertEqual(self.last("merged", "T1")["commit"], merge_commit)


class Writes(Home):
    def writes(self, event, command, *args, code=0):
        before = len(self.events())
        out = self.cli(command, *args)
        self.assertEqual(out.returncode, code, out.stdout + out.stderr)
        new = self.events()[before:]
        self.assertIn(event, [e["event"] for e in new])
        updated = re.search(r"^updated:[ \t]*(.*)$", self.state_text(), re.M)
        self.assertIsNotNone(updated)
        self.assertIn(updated.group(1).strip(), [e["time"] for e in new])

    def test_R13_AC1_return_gate_retry_merge_write_their_event_and_updated(self):
        self.task("T1")
        since = sh(self.repo, "git", "rev-parse", "HEAD")
        self.ok("start", "T1")
        self.commit("outside.py", "x = 1\n")
        work, brief = self.write_run("T1", "implementer", "STATUS: DONE\n")
        time.sleep(0.01)
        self.writes("returned", "return", "T1", "--work", work, "--brief", brief)
        time.sleep(0.01)
        self.writes("gate", "gate", "T1", "--since", since, code=3)
        time.sleep(0.01)
        self.writes("retried", "retry", "T1", "--reason", "r")
        since = self.done_run("T1")
        time.sleep(0.01)
        self.writes("gate", "gate", "T1", "--since", since)
        time.sleep(0.01)
        self.writes("merged", "merge", "T1", "--commit", sh(self.repo, "git", "rev-parse", "HEAD"))

    def test_R13_AC3_done_rows_stay_in_the_eleven_column_table(self):
        self.task("T1")
        self.task("T2", "--after", "T1")
        self.finish("T1")
        self.finish("T2")
        header, rows = self.task_table()
        self.assertEqual(header, COLUMNS)
        self.assertEqual(list(rows), ["T1", "T2"])
        for row in rows.values():
            self.assertEqual((row["status"], row["merged"]), ("done", "yes"))

    def test_R14_AC1_no_LOG_md_from_init_to_merge(self):
        self.task("T1")
        self.run_card("T1", "implementer", "STATUS: BLOCKED\n")
        self.ok("retry", "T1", "--reason", "r")
        self.finish("T1")
        cid = self.process("verifier")
        self.run_card(cid, "verifier", self.verifier_text())
        found = [os.path.join(d, n) for d, _, names in os.walk(os.path.join(self.home, ".the-factory"))
                 for n in names if n == "LOG.md"]
        self.assertEqual(found, [])


if __name__ == "__main__":
    unittest.main()
