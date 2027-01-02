"""Unit tests for the inside of ledger.py: the events whose commands live in ledger_runs.py and ledger_migrate.py,
written here by hand, and the edges the acceptance tests do not reach.

Run: python3 -m unittest discover -s scripts -p 'test_ledger_detail.py'
"""
import json
import os
import re
import subprocess
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
SCRIPT = os.path.join(HERE, "ledger.py")
TEMPLATE = os.path.join(HERE, os.pardir, "templates", "STATE.md")
sys.path.insert(0, HERE)
import check  # noqa: E402
import ledger  # noqa: E402

TOPIC = "t"


class Base(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = os.path.realpath(tmp.name)
        self.topic = os.path.join(self.home, ".the-factory", TOPIC)
        os.makedirs(self.topic)
        self.events_path = os.path.join(self.topic, "events.jsonl")
        self.state_path = os.path.join(self.topic, "STATE.md")
        self.clock = 0

    def cli(self, command, *args, topic=TOPIC):
        p = subprocess.run([sys.executable, "-B", SCRIPT, command, self.home, topic] + list(args),
                           capture_output=True, encoding="utf-8", timeout=30)
        return p.returncode, p.stdout, p.stderr

    def ok(self, command, *args):
        code, out, err = self.cli(command, *args)
        self.assertEqual(code, 0, out + err)
        return out

    def refused(self, command, *args):
        before = self.files()
        code, out, err = self.cli(command, *args)
        self.assertEqual((code, len(out.splitlines()), err), (1, 1, ""), out + err)
        self.assertEqual(self.files(), before)
        return out

    def files(self):
        found = {}
        for name in os.listdir(self.topic):
            with open(os.path.join(self.topic, name), "rb") as f:
                found[name] = f.read()
        return found

    def put(self, name, text):
        path = os.path.join(self.topic, name)
        with open(path, "w", encoding="utf-8") as f:
            f.write(text)
        return path

    def task(self, card, *extra):
        self.ok("task", card, "--repo", "api", "--reqs", "R1-AC1", "--role", "implementer", "--owns", "a/*", *extra)

    def hand(self, event, card, start, to, actor="orchestrator", reason="", **extra):
        """Append one event line written by hand, each a second after the one before."""
        self.clock += 1
        e = {"time": "2027-01-02T03:04:%02d.000Z" % self.clock, "topic": TOPIC, "card": card, "event": event,
             "from": start, "to": to, "actor": actor, "reason": reason}
        e.update(extra)
        with open(self.events_path, "a", encoding="utf-8") as f:
            f.write(json.dumps(e, ensure_ascii=False) + "\n")
        return e

    def created(self, card, to, actor="migrate", reason="", **extra):
        values = {"kind": "task", "role": "implementer", "title": "", "repo": "api", "reqs": ["R1-AC1"],
                  "owns": "a/*", "after": [], "parallel": "no", "model": "", "origin": []}
        return self.hand("created", card, "-", to, actor, reason, **dict(values, **extra))

    def migrated(self, **changes):
        values = {"from_format": 1, "to_format": 2, "phase": "build", "scale": "M", "attempt": "2", "fix-round": "1",
                  "panes": "p=x", "next": "go on", "repos": [
                      {"repo": "api", "branch": "factory/t", "base": "abc1234", "approved-tree": "-"}]}
        return self.hand("migrated", "-", "build", "build", "migrate", **dict(values, **changes))

    def events(self, event=None):
        with open(self.events_path, encoding="utf-8") as f:
            found = [json.loads(one) for one in f]
        return [e for e in found if event in (None, e["event"])]

    def cards(self):
        return {c["id"]: c for c in json.loads(self.ok("cards", "--json"))}

    def rows(self):
        text = check.strip_comments(check.read(self.state_path))
        return {r[0]: dict(zip(check.TASK_COLUMNS, r)) for r in check.table(text, check.TASK_COLUMNS)}


class RunEvents(Base):
    """returned, gate, merged, verified, retried."""

    def setUp(self):
        super().setUp()
        self.ok("init")
        self.task("T1")
        self.ok("start", "T1")

    def test_moves_failures_and_merge_reach_cards_and_table(self):
        failed = {"run": 1, "status": "BLOCKED", "copy": ""}
        self.hand("returned", "T1", "running", "problem", **failed)
        self.hand("retried", "T1", "problem", "ready", reason="again")
        self.hand("started", "T1", "ready", "running", run=2, role="implementer", model="", session="")
        self.hand("returned", "T1", "running", "running", run=2, status="DONE", copy="")
        last = self.hand("gate", "T1", "running", "failed", passed=False, lines=["x"], since="abc")
        self.hand("note", "T1", "failed", "failed", kind="k", text="x")
        card = self.cards()["T1"]
        self.assertEqual((card["state"], card["runs"], card["problems"], card["since"]),
                         ("failed", 2, 2, last["time"]))
        self.ok("retry", "T1", "--reason", "the human said so")
        self.ok("start", "T1")
        self.assertEqual(self.events("started")[-1]["run"], 3)
        self.assertEqual(self.rows()["T1"]["merged"], "-")
        self.hand("merged", "T1", "running", "done", commit="a" * 40)
        self.ok("note", "--kind", "k", "--text", "rebuild")
        self.assertEqual((self.rows()["T1"]["status"], self.rows()["T1"]["merged"]), ("done", "yes"))

    def test_answer_goes_back_to_problem_without_another_failure(self):
        self.hand("returned", "T1", "running", "problem", run=1, status="BLOCKED", copy="")
        self.ok("ask", "T1", "--kind", "question", "--text", "which")
        self.assertEqual(self.cards()["T1"]["problems"], 1)
        self.ok("answer", "T1", "--text", "that one")
        self.assertEqual((self.cards()["T1"]["state"], self.cards()["T1"]["problems"]), ("problem", 1))

    def test_any_write_makes_a_card_ready_once_its_predecessor_is_done(self):
        self.task("T2", "--after", "T1")
        self.hand("merged", "T1", "running", "done", commit="a" * 40)
        self.ok("note", "--kind", "k", "--text", "x")
        self.assertEqual([(e["card"], e["actor"]) for e in self.events("ready")], [("T2", "ledger")])

    def test_verification_from_verified_events(self):
        self.hand("merged", "T1", "running", "done", commit="a" * 40)
        self.assertEqual(self.cards()["T1"]["verification"],
                         {"mark": "none", "attempt": None, "fix_round": None, "fix_card": ""})
        rounds = (({"A": "UNVERIFIED", "B": "PASS"}, "unverified", 0), ({"A": "PASS"}, "passed", 1),
                  ({"A": "FAIL", "B": "UNVERIFIED"}, "failed", 2), ({"A": "PASS"}, "failed", 2),
                  ({"A": "FAIL"}, "failed", 4))
        for number, (verdicts, mark, fix_round) in enumerate(rounds):
            self.hand("verified", "T1", "done", "done", attempt=1, fix_round=number, verdicts=verdicts)
            found = self.cards()["T1"]["verification"]
            self.assertEqual((found["mark"], found["attempt"], found["fix_round"]), (mark, 1, fix_round), number)


class Migrated(Base):
    def test_migrated_events_alone_rebuild_the_state(self):
        self.migrated()
        self.created("T1", "done")
        self.created("T2", "done", reason="병합 기록 없음")
        self.created("T3", "running", after=["T1"])
        self.created("T4", "problem")
        self.ok("note", "--kind", "k", "--text", "x")
        text = check.read(self.state_path)
        self.assertEqual([check.kv(text, k) for k in ("format", "phase", "scale", "attempt", "fix-round", "panes",
                                                      "next")], ["2", "build", "M", "2", "1", "p=x", "go on"])
        self.assertEqual(check.table(text, ("repo", "branch")), [["api", "factory/t", "abc1234", "-"]])
        self.assertEqual({c: (r["status"], r["merged"], r["work"]) for c, r in self.rows().items()},
                         {"T1": ("done", "yes", "-"), "T2": ("done", "-", "-"), "T3": ("running", "-", "-"),
                          "T4": ("problem", "-", "-")})
        self.ok("repo", "api", "--base", "def5678")
        self.assertEqual(check.table(check.read(self.state_path), ("repo", "branch")),
                         [["api", "factory/t", "def5678", "-"]])

    def test_a_card_running_at_conversion_has_one_run_more(self):
        self.migrated()
        self.created("T1", "running")
        self.created("T2", "ready")
        self.hand("returned", "T1", "running", "ready", run=1, status="", copy="", reason="작업 파일 없음")
        self.assertEqual((self.cards()["T1"]["runs"], self.cards()["T2"]["runs"]), (1, 0))
        self.ok("start", "T1")
        self.ok("start", "T2")
        self.assertEqual([(e["card"], e["run"]) for e in self.events("started")], [("T1", 2), ("T2", 1)])

    def test_a_converted_problem_card_counts_as_started_for_plan(self):
        self.migrated()
        self.created("T1", "problem")
        self.ok("retry", "T1", "--reason", "r")
        plan = self.put("plan.md", "## Tasks\n\n| %s |\n|%s\n| T1 | api | R1-AC1 | implementer | - | other/* | - | no "
                        "| - | - | - |\n" % (" | ".join(check.TASK_COLUMNS), " --- |" * 11))
        self.assertIn("owns", self.refused("plan", "--from", plan))


class Moves(Base):
    """The moves only ledger_runs and ledger_migrate make, through View.add."""

    def view(self, state, kind="task"):
        self.created("X1", state, kind=kind)
        return ledger.View(TOPIC, self.events())

    def test_every_pair_outside_the_table_is_refused(self):
        columns = ledger.MIGRATED_COLUMNS + ("failed",)
        allowed = {
            "returned": {("running", to) for to in ("running", "problem", "failed", "ready")},
            "gate": {("running", to) for to in ("running", "problem", "failed")},
            "merged": {("running", "done")}, "verified": {("done", "done")},
            "retried": {("problem", "ready"), ("failed", "ready")}, "ready": {("waiting", "ready")},
            "started": {("ready", "running")},
        }
        for event, pairs in allowed.items():
            for start in columns:
                for to in columns:
                    view = ledger.View(TOPIC, [])
                    view.cards["X1"] = {"id": "X1", "state": start, "kind": "task", "role": "implementer",
                                        "asked_from": ""}
                    with self.subTest(event=event, start=start, to=to):
                        if (start, to) in pairs:
                            view.check(event, "X1", to)
                        else:
                            self.assertRaises(ledger.Refused, view.check, event, "X1", to)

    def test_process_cards_end_with_returned_and_never_fail(self):
        view = self.view("running", kind="process")
        for event, to in (("returned", "failed"), ("gate", "running"), ("merged", "done")):
            self.assertRaises(ledger.Refused, view.check, event, "X1", to)
        view.add("returned", "X1", "done", run=1, status="DONE", copy="")
        self.assertEqual(view.cards["X1"]["state"], "done")

    def test_only_migrate_creates_cards_in_other_columns(self):
        view = ledger.View(TOPIC, [])
        for actor, to in (("orchestrator", "done"), ("migrate", "failed"), ("migrate", None)):
            self.assertRaises(ledger.Refused, view.add, "created", "T1", to, actor=actor)

    def test_a_decision_that_is_refused_halfway_writes_nothing(self):
        self.ok("init")
        before = self.files()

        def decide(view):
            view.add("note", kind="k", text="x")
            view.add("note", "T9", kind="k", text="x")
        self.assertRaises(ledger.Refused, ledger.record, self.home, TOPIC, decide)
        self.assertEqual(self.files(), before)


class Readiness(Base):
    def test_chains_and_circles_of_replacement(self):
        self.created("T1", "done")
        self.created("T2", "running")
        for card, by in (("T3", ["T1"]), ("T4", ["T3", "T2"]), ("T5", []), ("T6", ["T7"]), ("T7", ["T6"])):
            self.created(card, "ready")
            self.hand("retired", card, "ready", "retired", replaced_by=by)
        view = ledger.View(TOPIC, self.events())
        for after, want in (([], "ready"), (["T3"], "ready"), (["T4"], "waiting"), (["T5"], "ready"),
                            (["T6"], "ready"), (["T99"], "waiting"), (["T1", "T2"], "waiting")):
            self.assertEqual(view.column(after), want, after)

    def test_a_card_that_replaces_its_predecessor_does_not_wait_for_itself(self):
        self.ok("init")
        self.task("T1")
        self.task("T2", "--after", "T1")
        self.ok("retire", "T1", "--by", "T2", "--reason", "T2 does both")
        self.assertEqual(self.cards()["T2"]["state"], "ready")


class Plan(Base):
    HEAD = "| %s |\n|%s\n" % (" | ".join(check.TASK_COLUMNS + ("replaces",)), " --- |" * 12)

    def setUp(self):
        super().setUp()
        self.ok("init")
        self.task("T1")
        self.task("T2")

    def plan(self, *rows, more=""):
        return self.put("plan.md", "## Tasks\n\n" + self.HEAD + "".join(r + "\n" for r in rows) + more)

    def row(self, card, role="implementer", after="-", replaces="-", parallel="no", owns="a/*"):
        return "| %s | api | R1-AC1 | %s | - | %s | %s | %s | - | - | - | %s |" % (card, role, owns, after, parallel,
                                                                                 replaces)

    def test_files_that_cannot_be_a_plan_are_refused(self):
        for name, rows in (("no rows", []), ("two rows", [self.row("T3"), self.row("T3")]),
                           ("id", [self.row("first")]), ("role", [self.row("T3", role="explorer")]),
                           ("parallel", [self.row("T3", parallel="maybe")]),
                           ("predecessor", [self.row("T3", after="T9")]), ("itself", [self.row("T3", after="T3")]),
                           ("replaces nothing", [self.row("T3", replaces="T9")]),
                           ("replaces a row", [self.row("T1"), self.row("T3", replaces="T1")]),
                           ("a pipe too many", [self.row("T3", owns="a|b")])):
            with self.subTest(name):
                self.refused("plan", "--from", self.plan(*rows))
        self.refused("plan", "--from", os.path.join(self.topic, "missing.md"))

    def test_later_rows_can_be_predecessors(self):
        self.ok("plan", "--from", self.plan(self.row("T3", after="T4"), self.row("T4")))
        self.assertEqual({c: v["state"] for c, v in self.cards().items() if c in ("T3", "T4")},
                         {"T3": "waiting", "T4": "ready"})

    def test_ready_to_waiting_is_the_move_of_the_set_event(self):
        self.ok("plan", "--from", self.plan(self.row("T2", after="T1")))
        e, = self.events("set")
        self.assertEqual((e["from"], e["to"], self.cards()["T2"]["since"]), ("ready", "waiting", e["time"]))

    def test_title_comes_from_the_brief_and_stays_without_one(self):
        self.ok("plan", "--from", self.plan(self.row("T1"), more="\n## Briefs\n\n### T1 A name | here\n"))
        self.ok("start", "T1")
        self.ok("plan", "--from", self.plan(self.row("T1")))
        self.assertEqual(self.cards()["T1"]["title"], "A name | here")

    def test_a_card_with_an_open_question_gets_no_new_predecessor(self):
        self.ok("ask", "T2", "--kind", "question", "--text", "q")
        self.refused("plan", "--from", self.plan(self.row("T2", after="T1")))


class Files(Base):
    def test_init_writes_the_template_with_its_values_filled_in(self):
        self.ok("init")
        want = check.read(TEMPLATE).replace("# STATE: <topic>", "# STATE: " + TOPIC, 1)
        want = re.sub(r"(?m)^next: .*$", "next: -", want, count=1)
        want = re.sub(r"(?m)^updated: .*$", "updated: " + self.events()[0]["time"], want, count=1)
        self.assertEqual(check.read(self.state_path), want)
        for event in self.events():
            self.assertEqual(set(event), {"time", "topic", "card", "event", "from", "to", "actor", "reason"})

    def test_text_that_could_break_a_line_or_hide_the_tables(self):
        self.ok("init")
        self.task("T1")
        self.ok("set", "next", "one\ntwo\u2028\x85<!-- three")
        self.assertEqual(check.kv(check.read(self.state_path), "next"), "one two < !-- three")
        self.assertEqual(list(self.rows()), ["T1"])
        self.assertEqual(self.events()[-1]["value"], "one\ntwo\u2028\x85<!-- three")
        with open(self.events_path, encoding="utf-8") as f:
            self.assertEqual(len(f.read().splitlines()), 3)

    def test_a_pipe_in_a_table_value_is_refused(self):
        self.ok("init")
        self.refused("task", "T1", "--repo", "api", "--reqs", "R1", "--role", "implementer", "--owns", "a|b")
        self.refused("repo", "api", "--branch", "a|b")

    def test_a_damaged_record_is_refused_with_its_line(self):
        self.ok("init")
        good = check.read(self.events_path)
        for bad, number in (("{\n", 2), ("[]\n", 2), ('{"time": "x"}\n', 2), (good.rstrip("\n"), 2)):
            with self.subTest(bad=bad):
                self.put("events.jsonl", good + bad)
                self.assertIn("line %d" % number, self.refused("note", "--kind", "k", "--text", "x"))
                self.refused("log")

    def test_repo_with_nothing_new_leaves_the_files_alone(self):
        self.ok("init")
        self.ok("repo", "api", "--branch", "b")
        before = self.files()
        self.ok("repo", "api", "--branch", "b")
        self.assertEqual(self.files(), before)

    def test_attempt_and_fix_round_take_numbers(self):
        self.ok("init")
        for field in ("attempt", "fix-round"):
            self.refused("set", field, "two")
        self.ok("set", "attempt", "3")
        self.assertEqual(ledger.load(self.home, TOPIC).rounds(), (3, 0))

    def test_format_is_read_above_the_first_heading_only(self):
        for text, want in (("# S\n\nformat: 2\n## R\n", "2"), ("# S\n\n## R\nformat: 2\n", "1"),
                           ("# S\n format: 2\n", "1"), ("format:  9 \nformat: 2\n", "9"), ("format:\n", "")):
            self.put("STATE.md", text)
            self.assertEqual(ledger.format_of(self.home, TOPIC), want, text)
        os.remove(self.state_path)
        self.assertIsNone(ledger.format_of(self.home, TOPIC))
        self.put("events.jsonl", "")
        self.assertEqual(ledger.format_of(self.home, TOPIC), "2")

    def test_a_new_format_state_without_events_is_not_overwritten(self):
        self.ok("init")
        os.remove(self.events_path)
        self.assertIn("events.jsonl", self.refused("note", "--kind", "k", "--text", "x"))

    def test_init_refuses_an_unknown_format(self):
        self.put("STATE.md", "format: 9\nphase: build\n")
        self.assertIn("이 플러그인 버전이 모르는 형식", self.refused("init"))
        self.put("events.jsonl", "a record this version cannot parse\n")
        self.assertIn("이 플러그인 버전이 모르는 형식", self.refused("init"))

    def test_init_points_a_topic_of_the_old_format_to_migrate(self):
        self.put("STATE.md", "phase: build\n")
        self.assertIn("ledger.py migrate", self.refused("init"))


class CommandLine(Base):
    def test_usage_errors_are_one_line_on_standard_error(self):
        self.ok("init")
        for args in (("nothing",), ("set", "phase", "x"), ("card", "--role", "implementer"), ("start",),
                     ("repo", "api")):
            with self.subTest(args=args):
                code, out, err = self.cli(*args)
                self.assertEqual((code, out, len(err.splitlines())), (2, "", 1), err)
        for topic in ("missing", "../t", ".."):
            with self.subTest(topic=topic):
                code, out, err = self.cli("cards", topic=topic)
                self.assertEqual((code, out, len(err.splitlines())), (2, "", 1), err)
        code, out, err = self.cli("init", topic="../x")
        self.assertEqual(code, 2)


if __name__ == "__main__":
    unittest.main()
