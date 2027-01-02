"""Unit tests for the inside of ledger_runs.py: what the acceptance tests of `return`, `gate`, `merge` and `verify`
do not reach. Where the answer of check.py matters, the command runs in this process with that step replaced.

Run: python3 -m unittest discover -s scripts -p 'test_ledger_runs_detail.py'
"""
import json
import os
import subprocess
import sys
import tempfile
import unittest
from types import SimpleNamespace
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
SCRIPT = os.path.join(HERE, "ledger.py")
sys.path.insert(0, HERE)
import ledger  # noqa: E402
import ledger_runs  # noqa: E402

TOPIC = "t"
BRANCH = "factory/t"
PROJECT = ("## Repos\n\n| repo | path | default-branch |\n| --- | --- | --- |\n| api | api | main |\n")
SPEC = "## Requirements\n\n- R1-AC1: one\n- R2-AC1: two\n"


class Base(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = os.path.realpath(tmp.name)
        self.repo = os.path.join(self.home, "api")
        self.topic = os.path.join(self.home, ".the-factory", TOPIC)
        os.makedirs(self.repo)
        self.git("init", "-q", "-b", "main")
        self.base = self.commit("a.txt")
        self.git("switch", "-q", "-c", BRANCH)
        self.put("../PROJECT.md", PROJECT)
        self.put("spec.md", SPEC)
        self.ok("init")
        self.ok("repo", "api", "--branch", BRANCH)

    def git(self, *args):
        return subprocess.run(["git", "-C", self.repo, "-c", "user.name=t", "-c", "user.email=t@example.invalid"]
                              + list(args), capture_output=True, text=True, check=True).stdout.strip()

    def commit(self, name):
        path = os.path.join(self.repo, name)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "a", encoding="utf-8") as f:
            f.write("x\n")
        self.git("add", "--", name)
        self.git("commit", "-q", "-m", name)
        return self.git("rev-parse", "HEAD")

    def put(self, name, text):
        path = os.path.join(self.topic, name)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as f:
            f.write(text)
        return path

    def cli(self, command, *args):
        p = subprocess.run([sys.executable, "-B", SCRIPT, command, self.home, TOPIC] + list(args),
                           capture_output=True, encoding="utf-8", timeout=60)
        return p.returncode, p.stdout, p.stderr

    def ok(self, command, *args):
        code, out, err = self.cli(command, *args)
        self.assertEqual(code, 0, out + err)
        return out.strip()

    def record(self):
        with open(os.path.join(self.topic, "events.jsonl"), "rb") as f:
            return f.read()

    def refused(self, command, *args):
        before = self.record()
        code, out, err = self.cli(command, *args)
        self.assertEqual((code, len(out.splitlines()), err), (1, 1, ""), out + err)
        self.assertEqual(self.record(), before)
        return out

    def last(self):
        return json.loads(self.record().splitlines()[-1])

    def task(self, card="T1", reqs="R1-AC1"):
        self.ok("task", card, "--repo", "api", "--reqs", reqs, "--role", "implementer", "--owns", "src/*")

    def returns(self, card, text):
        return self.ok("return", card, "--work", self.put("work/%s.md" % card, text))

    def returned(self, card="T1"):
        """Started, committed and returned DONE: what the gate needs. Gives the commit from before."""
        since = self.git("rev-parse", "HEAD")
        self.ok("start", card)
        self.commit("src/%s.py" % card)
        self.put("work/%s-implementer.md" % card, "STATUS: DONE\n")
        self.returns(card, "STATUS: DONE\n")
        return since


class Return(Base):
    def test_a_brief_that_is_not_there_is_refused(self):
        self.task()
        self.ok("start", "T1")
        work = self.put("work/T1.md", "STATUS: DONE\n")
        self.assertIn("no-such.md", self.refused("return", "T1", "--work", work, "--brief", "no-such.md"))

    def test_work_file_and_brief_of_one_name_do_not_overwrite_each_other(self):
        self.task()
        self.ok("start", "T1")
        brief, work = self.put("briefs/T1.md", "Brief.\n"), self.put("work/T1.md", "STATUS: DONE\n")
        os.utime(brief, (1, 1))
        self.assertIn("same name", self.refused("return", "T1", "--work", work, "--brief", brief))

    def test_a_copy_that_cannot_be_written_leaves_no_event(self):
        self.task()
        self.ok("start", "T1")
        self.put("runs", "a file where the folder should be\n")
        before = self.record()
        code, _, err = self.cli("return", "T1", "--work", self.put("work/T1.md", "STATUS: DONE\n"))
        self.assertEqual((code, len(err.splitlines())), (2, 1))
        self.assertEqual(self.record(), before)

    def test_the_reason_says_why_a_result_is_not_accepted(self):
        for text, reason in (("nothing\n", "no STATUS"), ("STATUS:\n", "no STATUS"),
                             ("STATUS: RUNNING\n", "RUNNING"), ("STATUS: BLOCKED\n", "BLOCKED")):
            with self.subTest(text=text):
                card = self.ok("card", "--role", "explorer")
                self.ok("start", card)
                self.assertEqual(self.returns(card, text), card + " problem")
                self.assertIn(reason, self.last()["reason"])

    def test_a_simplifier_whose_tree_cannot_be_looked_at_is_a_problem(self):
        unknown = self.ok("card", "--role", "simplifier")          # names no repository
        self.ok("start", unknown)
        self.assertEqual(self.returns(unknown, "STATUS: DONE\n"), unknown + " problem")
        self.git("switch", "-q", "main")                            # the topic branch is checked out nowhere
        card = self.ok("card", "--role", "simplifier", "--repo", "api")
        self.ok("start", card)
        self.assertEqual(self.returns(card, "STATUS: DONE\n"), card + " problem")
        self.assertIn("not checked out", self.last()["reason"])

    def test_a_question_about_a_problem_is_not_another_failure(self):
        self.task()
        self.ok("start", "T1")
        self.returns("T1", "STATUS: BLOCKED\n")
        self.ok("ask", "T1", "--kind", "k", "--text", "?")
        self.ok("answer", "T1", "--text", "!")
        self.ok("retry", "T1", "--reason", "r")
        self.ok("start", "T1")
        self.assertEqual(self.returns("T1", "STATUS: BLOCKED\n"), "T1 problem")


class Gate(Base):
    def test_a_question_between_return_and_gate_keeps_the_return(self):
        self.task()
        since = self.returned()
        self.ok("ask", "T1", "--kind", "k", "--text", "?")
        self.refused("gate", "T1", "--since", since)
        self.ok("answer", "T1", "--text", "!")
        self.assertEqual(self.ok("gate", "T1", "--since", since).splitlines(), ["ok", "T1 running"])

    def test_no_answer_from_check_py_is_not_a_failed_gate(self):
        for code, out, err in ((2, "", "usage"), (1, "", "Traceback\nSyntaxError: x"), (-9, "half a line", "")):
            with self.subTest(code=code), mock.patch.object(ledger_runs.subprocess, "run") as run:
                run.return_value = SimpleNamespace(returncode=code, stdout=out, stderr=err)
                with self.assertRaises(ledger.Refused):
                    ledger_runs.run_check(ledger, self.home, TOPIC, "ui")

    def test_an_answer_about_an_earlier_run_is_not_recorded(self):
        self.task()
        since = self.returned()

        def slow(*_):                       # while check.py works, another session fails the card and starts it again
            self.assertEqual(self.cli("gate", "T1", "--since", self.git("rev-parse", "HEAD"))[0], 3)
            self.ok("retry", "T1", "--reason", "r")
            self.returned()
            self.events = self.record()
            return True, ["ok"]
        args = SimpleNamespace(card="T1", since=since, fix=False)
        with mock.patch.object(ledger_runs, "run_check", slow), self.assertRaises(ledger.Refused):
            ledger_runs.run(ledger, "gate", self.home, TOPIC, args)
        self.assertEqual(self.record(), self.events)


class MergeAndVerify(Base):
    def test_merge_of_a_process_card_is_refused(self):
        card = self.ok("card", "--role", "explorer", "--repo", "api")
        self.ok("start", card)
        self.refused("merge", card, "--commit", self.base)

    def test_merge_without_a_topic_branch_is_refused(self):
        self.task()
        since = self.returned()
        self.ok("gate", "T1", "--since", since)
        self.ok("repo", "api", "--branch", "-")
        self.assertIn("no topic branch", self.refused("merge", "T1", "--commit", self.git("rev-parse", "HEAD")))

    def test_verify_of_a_file_that_is_not_there_is_refused(self):
        self.refused("verify", "--work", "no-such.md")


if __name__ == "__main__":
    unittest.main()
