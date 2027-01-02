"""Unit tests for the inside of ledger_migrate.py: refusals, failures halfway, and rows the acceptance tests do not have.

Run: python3 -m unittest discover -s scripts -p 'test_ledger_migrate_detail.py'
"""
import contextlib
import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
SCRIPT = os.path.join(HERE, "ledger.py")
sys.path.insert(0, HERE)
import check  # noqa: E402
import ledger  # noqa: E402
import ledger_migrate  # noqa: E402

TOPIC = "t"


def row(card, status, after="-", merged="-", parallel="no", owns="a/*"):
    return "| %s | api | R1-AC1 | implementer | sonnet/high | %s | %s | %s | %s | %s | - |\n" % (
        card, owns, after, parallel, status, merged)


def old_state(*rows, head="phase: build\nscale: M\nattempt: 1\nfix-round: 0\npanes: -\nnext: go\n"):
    return ("# STATE: t\n\n%supdated: 2026-12-31T00:00:00Z\n\n## Repos\n\n| repo | branch | base | approved-tree |\n"
            "| --- | --- | --- | --- |\n| api | factory/t | abc1234 | - |\n\n## Tasks\n\n| %s |\n|%s\n%s"
            "\n<!--\nstatus: todo | running | done | blocked | retired\n-->\n"
            % (head, " | ".join(check.TASK_COLUMNS), " --- |" * len(check.TASK_COLUMNS), "".join(rows)))


class Base(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = os.path.realpath(tmp.name)
        self.topic = os.path.join(self.home, ".the-factory", TOPIC)
        os.makedirs(self.topic)

    def put(self, name, text):
        with open(os.path.join(self.topic, name), "w", encoding="utf-8", newline="") as f:
            f.write(text)

    def files(self):
        found = {}
        for name in os.listdir(self.topic):
            with open(os.path.join(self.topic, name), "rb") as f:
                found[name] = f.read()
        return found

    def cli(self, command, *args):
        p = subprocess.run([sys.executable, "-B", SCRIPT, command, self.home, TOPIC, *args], capture_output=True,
                           encoding="utf-8", timeout=30)
        return p.returncode, p.stdout, p.stderr

    def ok(self, command, *args):
        code, out, err = self.cli(command, *args)
        self.assertEqual((code, err), (0, ""), out)
        return out

    def refused(self):
        before = self.files()
        code, out, err = self.cli("migrate")
        self.assertEqual((code, len(out.splitlines()), err), (1, 1, ""), out + err)
        self.assertEqual(self.files(), before)
        return out

    def events(self):
        return [json.loads(line) for line in self.files()["events.jsonl"].decode("utf-8").splitlines()]

    def states(self):
        return {e["card"]: e["to"] for e in self.events()[1:]}


class Refusals(Base):
    def test_a_state_that_cannot_be_read_whole_is_refused(self):
        good = old_state(row("T1", "done"))
        for text, word in (
                (old_state(row("T1", "done"), row("T2", "paused")), "paused"),
                (old_state(row("T1", "")), "T1"),
                (old_state(row("T1", "ready")), "ready"),
                (old_state(row("T1", "todo", owns="a | b")), "12 cells"),
                (old_state(row("T1", "done"), row("T1", "todo")), "two rows"),
                (old_state(row("T1", "todo", parallel="maybe")), "maybe"),
                (good.replace("phase: build\n", ""), "phase"),
                (good.replace("| id | repo |", "| key | repo |"), "Tasks"),
                (good.replace("| repo | branch |", "| name | branch |"), "Repos")):
            with self.subTest(word=word):
                self.put("STATE.md", text)
                self.assertIn(word, self.refused())

    def test_an_unknown_format_is_refused(self):
        self.put("STATE.md", old_state(head="format: 3\nphase: build\n"))
        out = self.refused()
        self.assertIn("3", out)
        self.assertIn("이 플러그인 버전이 모르는 형식", out)

    def test_a_folder_without_a_state_is_refused(self):
        self.refused()

    def test_what_an_earlier_conversion_left_is_not_overwritten(self):
        self.put("STATE.md", old_state(row("T1", "done")))
        self.put("STATE.v1.md", "another original\n")
        self.assertIn("STATE.v1.md", self.refused())
        os.remove(os.path.join(self.topic, "STATE.v1.md"))
        self.put("events.jsonl", "")
        self.assertIn("events.jsonl", self.refused())

    def test_a_copy_that_is_already_the_same_is_kept(self):
        text = old_state(row("T1", "done"))
        self.put("STATE.md", text)
        self.put("STATE.v1.md", text)
        self.ok("migrate")
        self.assertEqual(self.files()["STATE.v1.md"], text.encode("utf-8"))


class Failures(Base):
    def fail(self, name):
        """Run the conversion with one step of ledger.py failing; the files afterwards."""
        with mock.patch.object(ledger, name, side_effect=OSError("disk full")), \
                contextlib.redirect_stdout(io.StringIO()), self.assertRaises(OSError):
            ledger_migrate.run(ledger, self.home, TOPIC)
        return self.files()

    def test_the_topic_is_as_before_whichever_write_fails(self):
        self.put("STATE.md", old_state(row("T1", "done")))
        self.put("LOG.md", "a line\n")
        before = self.files()
        for step in ("append", "replace"):
            with self.subTest(step=step):
                self.assertEqual(self.fail(step), before)
        self.ok("migrate")
        self.assertEqual(self.files()["STATE.v1.md"], before["STATE.md"])

    def test_the_copy_exists_before_anything_is_rewritten(self):
        text = old_state(row("T1", "done"))
        self.put("STATE.md", text)
        seen = {}

        def append(folder, events):
            seen.update(self.files())
            raise OSError("stop")
        with mock.patch.object(ledger, "append", append), self.assertRaises(OSError):
            ledger_migrate.run(ledger, self.home, TOPIC)
        self.assertEqual(seen, {"STATE.md": text.encode("utf-8"), "STATE.v1.md": text.encode("utf-8")})


class Rows(Base):
    def test_todo_follows_the_rule_of_the_ledger_for_predecessors(self):
        self.put("LOG.md", row("T9", "done", merged="yes"))
        self.put("STATE.md", old_state(
            row("T1", "todo", after="T2"), row("T2", "retired"), row("T3", "todo", after="T2, `T9`"),
            row("T4", "todo", after="T2,T5"), row("T5", "todo"), row("T6", "todo", after="T99"),
            row("T7", "todo", after="T8"), row("T8", "done")))
        self.ok("migrate")
        self.assertEqual(self.states(), {"T9": "done", "T1": "ready", "T2": "retired", "T3": "ready", "T4": "waiting",
                                         "T5": "ready", "T6": "waiting", "T7": "ready", "T8": "done"})
        self.ok("note", "--kind", "k", "--text", "x")
        self.assertEqual([e["event"] for e in self.events()], ["migrated"] + ["created"] * 9 + ["note"])

    def test_only_task_rows_of_the_log_count_and_the_last_one_wins(self):
        self.put("LOG.md", "| id | repo |\n" + "| %s |\n" % " | ".join(check.TASK_COLUMNS)
                 + row("T1", "todo", owns="old/*") + row("T2", "waiting") + row("T3", "Done", merged="Yes")
                 + "text " + row("T4", "done") + row("T1", "done", merged="yes", owns="new/*"))
        self.put("STATE.md", old_state())
        self.ok("migrate")
        self.assertEqual(self.states(), {"T1": "done", "T3": "done"})
        self.assertEqual([(e["owns"], e["reason"]) for e in self.events()[1:]], [("new/*", ""), ("a/*", "")])

    def test_what_is_not_recorded_stays_empty(self):
        self.put("STATE.md", old_state("| T1 | - | - | implementer | - | - | - | - | todo | - | - |\n",
                                       head="phase: build\nscale: L\n"))
        self.ok("migrate")
        first, card = self.events()
        self.assertEqual([first[k] for k in ("scale", "attempt", "fix-round", "panes", "next")], ["L", "", "", "", ""])
        self.assertEqual([card[k] for k in ("repo", "reqs", "owns", "after", "parallel", "model")],
                         ["", [], "", [], "no", ""])

    def test_lines_below_the_first_heading_are_not_header_lines(self):
        self.put("STATE.md", old_state(head="phase: build\n") + "\nnext: not this\n")
        self.ok("migrate")
        self.assertEqual(self.events()[0]["next"], "")

    def test_crlf_lines(self):
        text = old_state(row("T1", "blocked")).replace("\n", "\r\n")
        self.put("STATE.md", text)
        self.ok("migrate")
        self.assertEqual((self.events()[0]["phase"], self.events()[0]["next"]), ("build", "go"))
        self.assertEqual(self.states(), {"T1": "problem"})
        self.assertEqual(self.files()["STATE.v1.md"], text.encode("utf-8"))


if __name__ == "__main__":
    unittest.main()
