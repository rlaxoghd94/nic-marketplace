"""Acceptance tests for the ledger.py commands that create and move cards.

Commands: plan, task, card, start, retry (refusals only), retire, ask, answer, cards. Each test builds a factory
home with an empty topic, runs ledger.py as a subprocess, and looks only at the exit code, the output,
events.jsonl and STATE.md.

Run: python3 -m unittest discover -s scripts -p 'test_ledger_cards.py'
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
TOPIC = "t"

PROJECT = (
    "# Project profile\n\nlanguage: en\n\n## Repos\n\n"
    "| repo | path | default-branch | format | lint | test | build | test-paths |\n"
    "| --- | --- | --- | --- | --- | --- | --- | --- |\n"
    "| api | api | main | UNKNOWN | UNKNOWN | make test | UNKNOWN | test/** |\n"
)

COMMON_KEYS = ("time", "topic", "card", "event", "from", "to", "actor", "reason")
CREATED_KEYS = ("kind", "role", "title", "repo", "reqs", "owns", "after", "parallel", "model", "origin")
CARD_KEYS = ("id", "kind", "role", "title", "repo", "state", "since", "runs", "problems", "reqs", "after",
             "origin", "replaced_by", "question", "verification")
TABLE_COLUMNS = ["id", "repo", "reqs", "agent", "model/effort", "owns", "after", "parallel", "status", "merged",
                 "work"]
TIME = re.compile(r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d\.\d{3}Z$")
PREFIXES = (("planner", "P"), ("verifier", "V"), ("simplifier", "S"), ("spec-critic", "C"), ("explorer", "E"),
            ("librarian", "L"), ("designer", "D"), ("risk-reviewer", "K"), ("ui-reviewer", "U"))


def row(card, after="-", owns=None, reqs="R1-AC1", agent="implementer", model="sonnet/high", parallel="no",
        status="-", merged="-", work="-", replaces="-", title=None):
    """One row of a planner's Tasks table; `title` is the heading of the card's brief."""
    cells = [card, "api", reqs, agent, model, owns or "src/%s/**" % card.lower(), after, parallel, status, merged,
             work]
    return {"id": card, "cells": cells, "replaces": replaces, "title": title}


def planner_file(rows, replaces_column=True):
    columns = TABLE_COLUMNS + (["replaces"] if replaces_column else [])
    lines = ["STATUS: DONE", "risk-review: no", "", "## Tasks", "",
             "| %s |" % " | ".join(columns), "|%s" % (" --- |" * len(columns))]
    for r in rows:
        cells = r["cells"] + ([r["replaces"]] if replaces_column else [])
        lines.append("| %s |" % " | ".join(cells))
    lines += ["", "## Briefs", ""]
    for r in rows:
        if r["title"]:
            lines += ["### %s %s" % (r["id"], r["title"]), "Goal: g", ""]
    return "\n".join(lines) + "\n"


class Topic(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = os.path.realpath(tmp.name)
        self.topic = os.path.join(self.home, ".the-factory", TOPIC)
        os.makedirs(os.path.join(self.topic, "work"))
        self.write(os.path.join(self.home, ".the-factory", "PROJECT.md"), PROJECT)
        self.plans = 0
        self.ok("init")

    # Running the command

    def write(self, path, text):
        with open(path, "w", encoding="utf-8") as f:
            f.write(text)

    def run_ledger(self, command, *args, env=None):
        return subprocess.run([sys.executable, "-B", SCRIPT, command, self.home, TOPIC] + list(args),
                              cwd=self.home, capture_output=True, text=True, timeout=30,
                              env=dict(os.environ, **(env or {})))

    def ok(self, command, *args, env=None):
        done = self.run_ledger(command, *args, env=env)
        self.assertEqual(done.returncode, 0, "%s %s: %s%s" % (command, args, done.stdout, done.stderr))
        return done.stdout

    def refused(self, command, *args):
        """Exit 1, one line on stdout, nothing on stderr, events.jsonl and STATE.md byte for byte as before."""
        before = self.files()
        done = self.run_ledger(command, *args)
        what = "%s %s -> %s%s" % (command, " ".join(args), done.stdout, done.stderr)
        self.assertEqual(done.returncode, 1, what)
        self.assertEqual(len(done.stdout.strip().splitlines()), 1, what)
        self.assertEqual(done.stderr, "", what)
        self.assertEqual(self.files(), before, what)

    def task(self, card, *extra, after=None):
        args = [card, "--repo", "api", "--reqs", "R1-AC1", "--role", "implementer",
                "--owns", "src/%s/**" % card.lower()]
        if after:
            args += ["--after", after]
        self.ok("task", *(args + list(extra)))

    def plan_path(self, rows, **kw):
        self.plans += 1
        path = os.path.join(self.topic, "work", "P%d-planner.md" % self.plans)
        self.write(path, planner_file(rows, **kw))
        return path

    def plan(self, rows, **kw):
        self.ok("plan", "--from", self.plan_path(rows, **kw))

    def card(self, role, *extra):
        out = self.ok("card", "--role", role, *extra)
        self.assertEqual(len(out.splitlines()), 1, out)
        return out.strip()

    # Looking at the result

    def read(self, name):
        with open(os.path.join(self.topic, name), "rb") as f:
            return f.read()

    def files(self):
        return self.read("events.jsonl"), self.read("STATE.md")

    def events(self, card=None, event=None):
        found = [json.loads(line) for line in self.read("events.jsonl").decode("utf-8").splitlines()]
        return [e for e in found
                if (card is None or e["card"] == card) and (event is None or e["event"] == event)]

    def only(self, card, event):
        found = self.events(card, event)
        self.assertEqual(len(found), 1, "%s %s: %s" % (card, event, found))
        return found[0]

    def new_events(self, command, *args):
        count = len(self.events())
        self.ok(command, *args)
        return self.events()[count:]

    def table(self):
        """The Tasks table of STATE.md: its header and the rows by card id."""
        text = self.read("STATE.md").decode("utf-8")
        section = re.split(r"^## Tasks[ \t]*$", text, flags=re.M)[1].split("<!--")[0]
        cells = [[c.strip() for c in line.strip().strip("|").split("|")]
                 for line in section.splitlines() if line.startswith("|")]
        header, rows = cells[0], cells[2:]
        for r in rows:
            self.assertEqual(len(r), len(header), r)
        return header, {r[0]: dict(zip(header, r)) for r in rows}

    def row_of(self, card):
        return self.table()[1][card]

    def cards(self):
        found = json.loads(self.ok("cards", "--json"))
        return {c["id"]: c for c in found}

    def state(self, card):
        return self.cards()[card]["state"]

    def assert_states(self, **expected):
        cards = self.cards()
        self.assertEqual({card: cards[card]["state"] for card in expected}, expected)


class EventShape(Topic):
    def assert_common(self, event):
        for key in COMMON_KEYS:
            self.assertIn(key, event)
        self.assertRegex(event["time"], TIME)
        self.assertEqual(event["topic"], TOPIC)

    def test_r1_ac1_created_and_ready_events(self):
        self.task("T1", "--model", "sonnet/high", "--title", "first thing")
        self.task("T2", "--parallel", "yes", "--origin", "T1", after="T1")
        first = self.only("T1", "created")
        second = self.only("T2", "created")
        for e in (first, second):
            self.assert_common(e)
            for key in CREATED_KEYS:
                self.assertIn(key, e)
        self.assertEqual((first["from"], first["to"], first["actor"]), ("-", "ready", "orchestrator"))
        self.assertEqual(
            {k: first[k] for k in CREATED_KEYS},
            {"kind": "task", "role": "implementer", "title": "first thing", "repo": "api", "reqs": ["R1-AC1"],
             "owns": "src/t1/**", "after": [], "parallel": "no", "model": "sonnet/high", "origin": []})
        self.assertEqual((second["from"], second["to"]), ("-", "waiting"))
        self.assertEqual((second["after"], second["parallel"], second["origin"], second["model"], second["title"]),
                         (["T1"], "yes", ["T1"], "", ""))

        self.ok("retire", "T1", "--reason", "not needed")
        ready = self.only("T2", "ready")
        self.assert_common(ready)
        self.assertEqual((ready["from"], ready["to"], ready["actor"]), ("waiting", "ready", "ledger"))

    def test_r1_ac1_started_asked_answered_retired_events(self):
        self.task("T1")
        self.ok("start", "T1", "--model", "opus", "--session", "s-1")
        self.ok("ask", "T1", "--kind", "permission", "--text", "may I")
        self.ok("answer", "T1", "--text", "yes you may")
        self.ok("retire", "T1", "--reason", "replanned")
        events = {name: self.only("T1", name) for name in ("started", "asked", "answered", "retired")}
        for e in events.values():
            self.assert_common(e)
            self.assertEqual(e["actor"], "orchestrator")
        moves = {name: (e["from"], e["to"]) for name, e in events.items()}
        self.assertEqual(moves, {"started": ("ready", "running"), "asked": ("running", "needs-human"),
                                 "answered": ("needs-human", "running"), "retired": ("running", "retired")})
        started = events["started"]
        self.assertEqual((started["run"], started["role"], started["model"], started["session"]),
                         (1, "implementer", "opus", "s-1"))
        self.assertEqual((events["asked"]["kind"], events["asked"]["text"]), ("permission", "may I"))
        self.assertEqual(events["answered"]["text"], "yes you may")
        self.assertEqual((events["retired"]["replaced_by"], events["retired"]["reason"]), ([], "replanned"))

    def test_r1_ac1_card_set_event(self):
        self.plan([row("T1", owns="src/a/**")])
        self.plan([row("T1", owns="src/b/**")])
        changed = self.only("T1", "set")
        self.assert_common(changed)
        self.assertEqual((changed["field"], changed["value"]), ("owns", "src/b/**"))
        self.assertEqual((changed["from"], changed["to"]), ("ready", "ready"))


class RefusedMoves(Topic):
    def five_states(self):
        """T1 ready, T2 waiting, T3 running, T4 needs-human, T5 retired."""
        self.task("T1")
        self.task("T2", after="T1")
        self.task("T3")
        self.ok("start", "T3")
        self.task("T4")
        self.ok("ask", "T4", "--kind", "question", "--text", "which")
        self.task("T5")
        self.ok("retire", "T5", "--reason", "replanned")
        self.assert_states(T1="ready", T2="waiting", T3="running", T4="needs-human", T5="retired")

    def test_r1_ac4_start_only_from_ready(self):
        self.five_states()
        for card in ("T2", "T3", "T4", "T5"):
            with self.subTest(card=card):
                self.refused("start", card)

    def test_r1_ac4_answer_only_from_needs_human(self):
        self.five_states()
        for card in ("T1", "T2", "T3", "T5"):
            with self.subTest(card=card):
                self.refused("answer", card, "--text", "a")

    def test_r1_ac4_ask_not_from_waiting_needs_human_or_retired(self):
        self.five_states()
        for card in ("T2", "T4", "T5"):
            with self.subTest(card=card):
                self.refused("ask", card, "--kind", "question", "--text", "q")

    def test_r1_ac4_retry_only_from_problem_or_failed(self):
        self.five_states()
        for card in ("T1", "T2", "T3", "T4", "T5"):
            with self.subTest(card=card):
                self.refused("retry", card, "--reason", "again")

    def test_r1_ac4_retired_card_cannot_be_retired_again(self):
        self.five_states()
        self.refused("retire", "T5", "--reason", "again")

    def test_r1_ac4_unknown_card(self):
        self.task("T1")
        for command, args in (("start", ()), ("ask", ("--kind", "question", "--text", "q")),
                              ("answer", ("--text", "a")), ("retry", ("--reason", "again")),
                              ("retire", ("--reason", "gone"))):
            with self.subTest(command=command):
                self.refused(command, "T99", *args)
        with self.subTest(command="note"):
            self.refused("note", "--card", "T99", "--kind", "memo", "--text", "x")

    def test_r1_ac4_status_column_of_the_planner_file_is_not_read(self):
        self.plan([row("T1", status="todo"), row("T2", status="blocked"),
                   row("T3", status="done", merged="yes", work="work/T3-implementer.md"),
                   row("T4", status="done", after="T3"), row("T5", status="running"),
                   row("T6", status="retired")])
        created = {e["card"]: (e["from"], e["to"]) for e in self.events(event="created")}
        self.assertEqual(created, {"T1": ("-", "ready"), "T2": ("-", "ready"), "T3": ("-", "ready"),
                                   "T4": ("-", "waiting"), "T5": ("-", "ready"), "T6": ("-", "ready")})
        self.assertEqual({c: r["status"] for c, r in self.table()[1].items()},
                         {"T1": "ready", "T2": "ready", "T3": "ready", "T4": "waiting", "T5": "ready",
                          "T6": "ready"})
        self.assertNotIn("yes", [r["merged"] for r in self.table()[1].values()])


class ReadyAgain(Topic):
    def assert_made_ready_by_ledger(self, card):
        ready = self.only(card, "ready")
        self.assertEqual((ready["from"], ready["to"], ready["actor"]), ("waiting", "ready", "ledger"))
        self.assertEqual(self.row_of(card)["status"], "ready")

    def test_r2_ac2_retire_without_replacement_drops_the_predecessor(self):
        self.task("T1")
        self.task("T2")
        self.task("T3", after="T1,T2")
        self.ok("retire", "T1", "--reason", "dropped")
        self.assert_states(T3="waiting")
        self.assertEqual(self.events("T3", "ready"), [])
        self.ok("retire", "T2", "--reason", "dropped")
        self.assert_made_ready_by_ledger("T3")

    def test_r2_ac2_predecessor_replaced_by_two_is_read_as_both(self):
        self.plan([row("T1"), row("T2", after="T1")])
        self.plan([row("T3", replaces="T1"), row("T4", replaces="T1")])
        self.assert_states(T1="retired", T2="waiting", T3="ready", T4="ready")
        self.ok("retire", "T3", "--reason", "dropped")
        self.assert_states(T2="waiting")
        self.ok("retire", "T4", "--reason", "dropped")
        self.assert_made_ready_by_ledger("T2")

    def test_r2_ac2_retire_by_another_card_keeps_the_dependent_waiting(self):
        self.task("T1")
        self.task("T2", after="T1")
        self.task("T3")
        self.ok("retire", "T1", "--by", "T3", "--reason", "replanned")
        self.assertEqual(self.only("T1", "retired")["replaced_by"], ["T3"])
        self.assert_states(T2="waiting")

    def test_r2_ac2_new_card_after_a_retired_card_is_ready(self):
        self.task("T1")
        self.ok("retire", "T1", "--reason", "dropped")
        self.task("T2", after="T1")
        self.assert_states(T2="ready")


class Start(Topic):
    def test_r2_ac3_model_and_session_are_recorded(self):
        self.task("T1", "--model", "sonnet/high")
        self.ok("start", "T1", "--model", "opus/medium", "--session", "pane-7")
        started = self.only("T1", "started")
        self.assertEqual((started["run"], started["model"], started["session"]), (1, "opus/medium", "pane-7"))

    def test_r2_ac3_values_not_passed_are_empty(self):
        self.task("T1", "--model", "sonnet/high")
        env = {"CLAUDE_SESSION_ID": "from-env", "CLAUDE_CODE_SESSION_ID": "from-env", "REX_SESSION": "from-env"}
        self.ok("start", "T1", env=env)
        started = self.only("T1", "started")
        self.assertEqual((started["model"], started["session"]), ("", ""))

    def test_r2_ac3_run_counts_the_started_events_of_that_card_only(self):
        self.task("T1")
        self.task("T2")
        self.ok("start", "T1")
        self.ok("ask", "T1", "--kind", "question", "--text", "q")
        self.ok("answer", "T1", "--text", "a")
        self.ok("start", "T2")
        self.assertEqual(self.only("T1", "started")["run"], 1)
        self.assertEqual(self.only("T2", "started")["run"], 1)
        self.assertEqual((self.cards()["T1"]["runs"], self.cards()["T2"]["runs"]), (1, 1))


class Replaces(Topic):
    def test_r2_ac5_replaced_cards_are_retired_with_replaced_by(self):
        self.plan([row("T1"), row("T2", after="T1")])
        self.plan([row("T3", replaces="T1"), row("T4", replaces="T1,T2")])
        self.assert_states(T1="retired", T2="retired", T3="ready", T4="ready")
        first, second = self.only("T1", "retired"), self.only("T2", "retired")
        self.assertEqual((first["from"], first["to"]), ("ready", "retired"))
        self.assertEqual((second["from"], second["to"]), ("waiting", "retired"))
        self.assertEqual(sorted(first["replaced_by"]), ["T3", "T4"])
        self.assertEqual(second["replaced_by"], ["T4"])
        self.assertEqual(sorted(self.cards()["T1"]["replaced_by"]), ["T3", "T4"])
        self.assertEqual({c: r["status"] for c, r in self.table()[1].items()},
                         {"T1": "retired", "T2": "retired", "T3": "ready", "T4": "ready"})

    def test_r2_ac5_running_and_needs_human_cards_can_be_replaced(self):
        self.plan([row("T1"), row("T2")])
        self.ok("start", "T1")
        self.ok("ask", "T2", "--kind", "question", "--text", "q")
        self.plan([row("T3", replaces="T1,T2")])
        self.assert_states(T1="retired", T2="retired")
        self.assertEqual(self.only("T1", "retired")["from"], "running")
        self.assertEqual(self.only("T2", "retired")["from"], "needs-human")


class CardsJson(Topic):
    def test_r2_ac6_every_card_has_every_key_in_creation_order(self):
        self.plan([row("T1", title="Build the thing", reqs="R1-AC1,R1-AC2"), row("T2", after="T1")])
        process = self.card("planner", "--title", "split the spec")
        self.task("T3", "--origin", "T1", "--title", "fix the thing")
        self.ok("retire", "T2", "--by", "T3", "--reason", "replanned")
        found = json.loads(self.ok("cards", "--json"))
        self.assertIsInstance(found, list)
        self.assertEqual([c["id"] for c in found], ["T1", "T2", process, "T3"])
        for c in found:
            for key in CARD_KEYS:
                self.assertIn(key, c, c["id"])
        cards = {c["id"]: c for c in found}
        expected = {
            "T1": {"kind": "task", "role": "implementer", "title": "Build the thing", "repo": "api",
                   "state": "ready", "runs": 0, "problems": 0, "reqs": ["R1-AC1", "R1-AC2"], "after": [],
                   "origin": [], "replaced_by": [], "question": ""},
            "T2": {"title": "", "state": "retired", "after": ["T1"], "replaced_by": ["T3"]},
            process: {"kind": "process", "role": "planner", "title": "split the spec", "state": "ready",
                      "after": [], "runs": 0},
            "T3": {"title": "fix the thing", "origin": ["T1"]},
        }
        for card, values in expected.items():
            self.assertEqual({k: cards[card][k] for k in values}, values, card)

    def test_r2_ac6_since_runs_and_question_follow_the_moves(self):
        self.task("T1")
        self.assertEqual(self.cards()["T1"]["since"], self.only("T1", "created")["time"])
        self.ok("start", "T1")
        self.ok("note", "--card", "T1", "--kind", "memo", "--text", "still going")
        running = self.cards()["T1"]
        self.assertEqual((running["state"], running["runs"], running["question"]), ("running", 1, ""))
        self.assertEqual(running["since"], self.only("T1", "started")["time"])

        self.ok("ask", "T1", "--kind", "question", "--text", "first question")
        self.ok("answer", "T1", "--text", "an answer")
        self.assertEqual(self.cards()["T1"]["question"], "")
        self.ok("ask", "T1", "--kind", "question", "--text", "second question")
        waiting_for_human = self.cards()["T1"]
        self.assertEqual((waiting_for_human["state"], waiting_for_human["question"]),
                         ("needs-human", "second question"))
        self.assertEqual(waiting_for_human["since"], self.events("T1", "asked")[-1]["time"])


class RetiredIds(Topic):
    def setUp(self):
        super().setUp()
        self.plan([row("T1"), row("T2")])
        self.ok("retire", "T1", "--reason", "replanned")

    def test_r2_ac7_plan_with_a_retired_id_is_refused_whole(self):
        self.refused("plan", "--from", self.plan_path([row("T1"), row("T2"), row("T3")]))
        self.assertNotIn("T3", self.cards())

    def test_r2_ac7_plan_with_a_retired_id_and_new_values_is_refused(self):
        self.refused("plan", "--from", self.plan_path([row("T1", owns="src/other/**")]))

    def test_r2_ac7_task_with_a_retired_id_is_refused(self):
        self.refused("task", "T1", "--repo", "api", "--reqs", "R1-AC1", "--role", "implementer",
                     "--owns", "src/new/**")


class ProcessCards(Topic):
    def test_r3_ac1_each_role_has_its_prefix_and_counts_on_its_own(self):
        for role, prefix in PREFIXES:
            with self.subTest(role=role):
                self.assertEqual(self.card(role), prefix + "1")
                self.assertEqual(self.card(role), prefix + "2")

    def test_r3_ac1_process_card_is_recorded_but_not_in_the_tasks_table(self):
        self.task("T1")
        card = self.card("explorer", "--repo", "api", "--title", "look around")
        created = self.only(card, "created")
        self.assertEqual((created["kind"], created["role"], created["repo"], created["title"], created["after"],
                          created["from"], created["to"]),
                         ("process", "explorer", "api", "look around", [], "-", "ready"))
        self.assertEqual(sorted(self.table()[1]), ["T1"])
        self.ok("start", card)
        self.assertEqual(self.state(card), "running")
        self.assertEqual(sorted(self.table()[1]), ["T1"])

    def test_r3_ac1_a_retired_number_is_not_reused(self):
        self.assertEqual(self.card("planner"), "P1")
        self.ok("retire", "P1", "--reason", "gone")
        self.assertEqual(self.card("planner"), "P2")

    def test_r3_ac1_number_taken_by_a_task_card_is_skipped(self):
        self.task("V1")
        self.assertEqual(self.card("verifier"), "V2")

    def test_r3_ac1_task_with_an_existing_id_is_refused(self):
        self.assertEqual(self.card("planner"), "P1")
        self.task("T1")
        for card in ("P1", "T1"):
            with self.subTest(card=card):
                self.refused("task", card, "--repo", "api", "--reqs", "R1-AC1", "--role", "implementer",
                             "--owns", "src/x/**")

    def test_r3_ac1_plan_row_with_a_process_card_id_is_refused(self):
        self.assertEqual(self.card("planner"), "P1")
        self.refused("plan", "--from", self.plan_path([row("P1")]))


class WritingCommands(Topic):
    def assert_wrote(self, events, name, card):
        """The command appended `name` for `card`, and STATE.md's updated: line carries the time of this run."""
        self.assertIn((name, card), [(e["event"], e["card"]) for e in events])
        updated = re.search(r"^updated:[ \t]*(.*?)[ \t]*$", self.read("STATE.md").decode("utf-8"), flags=re.M)
        self.assertIsNotNone(updated, "no updated: line")
        self.assertIn(updated.group(1), [e["time"] for e in events])

    def test_r13_ac1_plan(self):
        self.assert_wrote(self.new_events("plan", "--from", self.plan_path([row("T1")])), "created", "T1")

    def test_r13_ac1_plan_that_replaces(self):
        self.plan([row("T1")])
        events = self.new_events("plan", "--from", self.plan_path([row("T2", replaces="T1")]))
        self.assert_wrote(events, "created", "T2")
        self.assert_wrote(events, "retired", "T1")

    def test_r13_ac1_task(self):
        events = self.new_events("task", "T1", "--repo", "api", "--reqs", "R1-AC1", "--role", "test-writer",
                                 "--owns", "test/**")
        self.assert_wrote(events, "created", "T1")
        self.assertEqual(self.row_of("T1")["agent"], "test-writer")

    def test_r13_ac1_card(self):
        self.assert_wrote(self.new_events("card", "--role", "designer"), "created", "D1")

    def test_r13_ac1_start_retire_ask_answer(self):
        self.task("T1")
        self.assert_wrote(self.new_events("start", "T1"), "started", "T1")
        self.assert_wrote(self.new_events("ask", "T1", "--kind", "question", "--text", "q"), "asked", "T1")
        self.assert_wrote(self.new_events("answer", "T1", "--text", "a"), "answered", "T1")
        self.assert_wrote(self.new_events("retire", "T1", "--reason", "r"), "retired", "T1")

    def test_r13_ac1_cards_writes_nothing(self):
        self.task("T1")
        self.task("T2", after="T1")

        def snapshot():
            found = {}
            for folder, _, names in os.walk(self.home):
                for name in names:
                    path = os.path.join(folder, name)
                    with open(path, "rb") as f:
                        found[path] = (os.stat(path).st_mtime_ns, f.read())
            return found

        before = snapshot()
        self.ok("cards")
        self.ok("cards", "--json")
        self.assertEqual(snapshot(), before)


class PlanAgain(Topic):
    ROWS = [row("T1", title="one"), row("T2", after="T1", title="two"), row("T3", title="three")]

    def test_r13_ac2_the_same_file_twice_adds_nothing(self):
        path = self.plan_path(self.ROWS)
        self.ok("plan", "--from", path)
        before = self.files()
        self.ok("plan", "--from", path)
        self.assertEqual(self.files(), before)

    def test_r13_ac2_the_same_file_after_a_start_adds_nothing(self):
        path = self.plan_path(self.ROWS)
        self.ok("plan", "--from", path)
        self.ok("start", "T1")
        before = self.files()
        self.ok("plan", "--from", path)
        self.assertEqual(self.files(), before)

    def test_r13_ac2_the_same_replacing_file_twice_adds_nothing(self):
        self.plan([row("T1")])
        path = self.plan_path([row("T2", replaces="T1")])
        self.ok("plan", "--from", path)
        before = self.files()
        self.ok("plan", "--from", path)
        self.assertEqual(self.files(), before)

    def test_r13_ac2_a_table_without_replaces_column(self):
        self.plan([row("T1"), row("T2", after="T1")], replaces_column=False)
        self.assert_states(T1="ready", T2="waiting")
        self.assertEqual(self.events(event="retired"), [])

    def test_r13_ac2_changed_owns_of_an_unstarted_card(self):
        self.plan([row("T1"), row("T2", after="T1")])
        self.plan([row("T1"), row("T2", after="T1", owns="src/new/**, tests/new/**")])
        self.assertEqual(self.row_of("T2")["owns"], "src/new/**, tests/new/**")
        changed = self.only("T2", "set")
        self.assertEqual((changed["field"], changed["value"], changed["from"], changed["to"]),
                         ("owns", "src/new/**, tests/new/**", "waiting", "waiting"))
        self.assertEqual(self.events("T1", "set"), [])
        self.assertEqual(len(self.events(event="created")), 2)

    def test_r13_ac2_removed_after_makes_the_card_ready(self):
        self.plan([row("T1"), row("T2", after="T1")])
        self.plan([row("T1"), row("T2")])
        changed = self.only("T2", "set")
        self.assertEqual((changed["field"], changed["value"]), ("after", []))
        self.assertEqual(self.row_of("T2")["after"], "-")
        self.assert_states(T2="ready")
        self.assertEqual(self.row_of("T2")["status"], "ready")

    def test_r13_ac2_added_after_makes_the_card_waiting(self):
        self.plan([row("T1"), row("T2")])
        self.plan([row("T1"), row("T2", after="T1")])
        changed = self.only("T2", "set")
        self.assertEqual((changed["field"], changed["value"]), ("after", ["T1"]))
        self.assertEqual(self.row_of("T2")["after"], "T1")
        self.assert_states(T2="waiting")
        self.assertEqual(self.row_of("T2")["status"], "waiting")
        self.refused("start", "T2")

    def test_r13_ac2_changed_value_of_a_started_card_is_refused(self):
        self.plan([row("T1"), row("T2")])
        self.ok("start", "T1")
        for name, changed in (("owns", row("T1", owns="src/else/**")), ("after", row("T1", after="T2")),
                              ("model", row("T1", model="opus/medium"))):
            with self.subTest(changed=name):
                self.refused("plan", "--from", self.plan_path([changed, row("T2"), row("T3")]))
        self.assertNotIn("T3", self.cards())


class TasksTable(Topic):
    def test_r13_ac3_retired_rows_stay_in_the_eleven_column_table(self):
        self.plan([row("T1"), row("T2")])
        self.card("planner")
        self.ok("retire", "T1", "--reason", "replanned")
        self.plan([row("T3", replaces="T2")])
        header, rows = self.table()
        self.assertEqual(header, TABLE_COLUMNS)
        self.assertEqual(list(rows), ["T1", "T2", "T3"])
        self.assertEqual([rows[c]["status"] for c in rows], ["retired", "retired", "ready"])
        self.assertEqual((rows["T1"]["repo"], rows["T1"]["reqs"], rows["T1"]["agent"], rows["T1"]["model/effort"],
                          rows["T1"]["owns"]),
                         ("api", "R1-AC1", "implementer", "sonnet/high", "src/t1/**"))


if __name__ == "__main__":
    unittest.main()
