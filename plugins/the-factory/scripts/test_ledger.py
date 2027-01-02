"""Acceptance tests for ledger.py: the event log, the STATE.md it rebuilds, and the topic-level commands.

Run: python3 -m unittest discover -s scripts -p 'test_ledger.py'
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
COMMON = ("time", "topic", "card", "event", "from", "to", "actor", "reason")
TIME = re.compile(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d\.\d{3}Z")
PHASES = ("spec", "interview", "plan", "build", "simplify", "verify", "report", "awaiting-human",
          "approved", "shipped", "dropped")
UNKNOWN_FORMAT = "이 플러그인 버전이 모르는 형식"

PROJECT = (
    "# Project profile\n\nlanguage: en\n\n## Repos\n\n"
    "| repo | path | default-branch | format | lint | test | build | test-paths |\n"
    "| --- | --- | --- | --- | --- | --- | --- | --- |\n"
    "| api | api | main | UNKNOWN | UNKNOWN | make test | UNKNOWN | test/** |\n"
)

# The STATE.md a topic has before this change: no `format:` line, five status words.
OLD_STATE = """# STATE: old-topic

phase: build
scale: M
attempt: 1
fix-round: 0
panes: -
next: wait for T2
updated: 2026-12-01T00:00:00Z

## Repos

Only repositories this topic changes. A row is added when the topic branch is created there.

| repo | branch | base | approved-tree |
| --- | --- | --- | --- |
| api | factory/old-topic | abc1234 | - |

## Tasks

| id | repo | reqs | agent | model/effort | owns | after | parallel | status | merged | work |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| T1 | api | R1-AC1 | implementer | sonnet/high | src/* | - | no | done | yes | work/T1-implementer.md |
| T2 | api | R1-AC2 | implementer | sonnet/high | lib/* | T1 | no | running | - | - |

<!--
format: 2 is what a newer topic says, above the first heading.
status: todo | running | done | blocked | retired
-->
"""

PLAN = (
    "# Plan\n\n## Tasks\n\n"
    "| id | repo | reqs | agent | model/effort | owns | after | parallel | status | merged | work | replaces |\n"
    "| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |\n"
    "| T9 | api | R1-AC1 | implementer | sonnet/high | docs/* | - | no | - | - | - | - |\n"
)


def put(path, text):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        f.write(text)


def git(cwd, *args):
    return subprocess.run(("git", "-c", "user.name=t", "-c", "user.email=t@example.invalid") + args,
                          cwd=cwd, capture_output=True, text=True, check=True).stdout.strip()


class Home(unittest.TestCase):
    """A factory home with a project profile and one git repository `api`. No topic yet."""

    topic_name = TOPIC

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = os.path.realpath(tmp.name)
        self.topic = os.path.join(self.home, ".the-factory", self.topic_name)
        self.events_path = os.path.join(self.topic, "events.jsonl")
        self.state_path = os.path.join(self.topic, "STATE.md")
        put(os.path.join(self.home, ".the-factory", "PROJECT.md"), PROJECT)
        repo = os.path.join(self.home, "api")
        os.makedirs(repo)
        git(repo, "init", "-q", "-b", "main")
        git(repo, "commit", "-q", "--allow-empty", "-m", "init")
        self.sha = git(repo, "rev-parse", "HEAD")

    # -- running the script

    def argv(self, command, *args):
        return [sys.executable, "-B", SCRIPT, command, self.home, self.topic_name] + list(args)

    def run_ledger(self, command, *args):
        return subprocess.run(self.argv(command, *args), cwd=self.home, capture_output=True,
                              encoding="utf-8", timeout=60)

    def ok(self, command, *args):
        p = self.run_ledger(command, *args)
        self.assertEqual(p.returncode, 0, "%s %s\nstdout: %s\nstderr: %s" % (command, args, p.stdout, p.stderr))
        return p

    def refused(self, command, *args):
        """Exit 1, one line on stdout, nothing on stderr, no file of the topic changed or added."""
        before = self.snapshot()
        p = self.run_ledger(command, *args)
        self.assertEqual(p.returncode, 1, "%s %s\nstdout: %s\nstderr: %s" % (command, args, p.stdout, p.stderr))
        self.assertEqual(len(p.stdout.strip().splitlines()), 1, p.stdout)
        self.assertEqual(p.stderr, "")
        self.assertEqual(self.snapshot(), before, "a refused command changed the topic folder")
        return p.stdout.strip()

    def added(self, command, *args):
        """Run a command that must succeed and return the events it appended."""
        before = len(self.events()) if os.path.exists(self.events_path) else 0
        self.ok(command, *args)
        return self.events()[before:]

    # -- reading what it wrote

    def snapshot(self):
        files = {}
        for root, _, names in os.walk(self.topic):
            for name in names:
                # a lock file is not part of the record
                if name.endswith(".lock") or name == "lock" or name.startswith(".lock"):
                    continue
                path = os.path.join(root, name)
                with open(path, "rb") as f:
                    files[os.path.relpath(path, self.topic)] = f.read()
        return files

    def raw_events(self):
        with open(self.events_path, "rb") as f:
            return f.read()

    def events(self):
        data = self.raw_events()
        self.assertTrue(data.endswith(b"\n"), "events.jsonl does not end with a newline")
        return [json.loads(line) for line in data.decode("utf-8")[:-1].split("\n")]

    def state(self):
        with open(self.state_path, encoding="utf-8") as f:
            return f.read()

    def header(self, key):
        head = self.state().split("\n## ", 1)[0]
        values = re.findall(r"^%s:[ \t]*(.*?)[ \t]*$" % re.escape(key), head, flags=re.M)
        self.assertEqual(len(values), 1, "one `%s:` line expected in:\n%s" % (key, head))
        return values[0]

    def table(self, heading):
        """The data rows of the table under `## <heading>`, each a list of cells."""
        text = self.state()
        self.assertIn("\n## %s\n" % heading, text)
        section = re.split(r"\n## |\n<!--", text.split("\n## %s\n" % heading, 1)[1])[0]
        rows = [[c.strip() for c in line.strip()[1:-1].split("|")]
                for line in section.splitlines() if line.startswith("|")]
        return rows[2:]

    def assert_state_matches_events(self):
        """R1-AC3: each row's status is the `to` of the card's last move, `phase:` that of the last topic event."""
        events = self.events()
        moved, tasks = {}, []
        for e in events:
            if e["event"] == "created" and e["kind"] == "task":
                tasks.append(e["card"])
            if e["card"] != "-" and e["from"] != e["to"]:
                moved[e["card"]] = e["to"]
        rows = self.table("Tasks")
        self.assertEqual({r[0]: r[8] for r in rows}, {c: moved[c] for c in tasks})
        self.assertEqual(len(rows), len(tasks))
        self.assertEqual(self.header("phase"), [e for e in events if e["card"] == "-"][-1]["to"])

    def assert_common(self, event):
        for key in COMMON:
            self.assertIn(key, event, event)
            self.assertIsInstance(event[key], str, (key, event))
        self.assertRegex(event["time"], "^%s$" % TIME.pattern)
        self.assertEqual(event["topic"], self.topic_name)

    def task(self, card, *extra):
        return self.ok("task", card, "--repo", "api", "--reqs", "R1-AC1", "--role", "implementer",
                       "--owns", "src/*", *extra)


class EventLines(Home):

    def test_R1_AC1_every_event_is_an_object_with_the_common_keys_and_its_own(self):
        self.ok("init")
        self.ok("phase", "plan")
        self.ok("set", "scale", "M")
        self.ok("repo", "api", "--branch", "factory/t", "--base", self.sha)
        self.ok("note", "--kind", "decision", "--text", "한국어 메모 | with a pipe")

        events = self.events()
        self.assertEqual([e["event"] for e in events], ["phase", "phase", "set", "set", "set", "note"])
        for e in events:
            self.assert_common(e)
            self.assertEqual(e["card"], "-")
            self.assertEqual(e["actor"], "orchestrator")
        for e in events:
            if e["event"] == "set":
                self.assertIsInstance(e["field"], str)
                self.assertIsInstance(e["value"], str)
                self.assertEqual((e["from"], e["to"]), ("plan", "plan"))
        note = events[-1]
        self.assertEqual((note["kind"], note["text"]), ("decision", "한국어 메모 | with a pipe"))
        self.assertEqual((note["from"], note["to"]), ("plan", "plan"))

    def test_R1_AC1_a_note_on_a_card_keeps_the_card_column(self):
        self.ok("init")
        self.task("T1")
        note, = self.added("note", "--card", "T1", "--kind", "risk", "--text", "x")
        self.assert_common(note)
        self.assertEqual((note["event"], note["card"], note["from"], note["to"]), ("note", "T1", "ready", "ready"))
        self.assertEqual((note["kind"], note["text"]), ("risk", "x"))

    def test_R1_AC2_earlier_lines_stay_byte_for_byte(self):
        self.ok("init")
        steps = [
            ("phase", "build"),
            ("set", "next", "start T1"),
            ("repo", "api", "--branch", "factory/t"),
            ("task", "T1", "--repo", "api", "--reqs", "R1-AC1", "--role", "implementer", "--owns", "src/*"),
            ("start", "T1"),
            ("note", "--kind", "k", "--text", "첫 메모"),
            ("retire", "T1", "--reason", "replaced"),
            ("note", "--kind", "k", "--text", "둘째 메모"),
        ]
        for step in steps:
            before = self.raw_events()
            self.ok(*step)
            after = self.raw_events()
            self.assertTrue(after.startswith(before), step)
            self.assertGreater(len(after), len(before), step)


class Consistency(Home):

    def test_R1_AC3_state_follows_the_events_after_each_write(self):
        self.ok("init")
        self.assert_state_matches_events()
        steps = [
            ("phase", "build"),
            ("task", "T1", "--repo", "api", "--reqs", "R1-AC1", "--role", "implementer", "--owns", "a/*"),
            ("task", "T2", "--repo", "api", "--reqs", "R1-AC2", "--role", "implementer", "--owns", "b/*",
             "--after", "T1"),
            ("task", "T3", "--repo", "api", "--reqs", "R1-AC3", "--role", "test-writer", "--owns", "c/*"),
            ("start", "T1"),
            ("retire", "T3", "--reason", "not needed"),
            ("phase", "simplify"),
            ("retire", "T1", "--reason", "replanned"),
            ("phase", "verify"),
        ]
        for step in steps:
            self.ok(*step)
            self.assert_state_matches_events()
        self.assertEqual([r[0] for r in self.table("Tasks")], ["T1", "T2", "T3"])
        self.assertEqual(self.header("phase"), "verify")

    def test_R1_AC5_twenty_concurrent_notes_are_all_recorded(self):
        self.ok("init")
        self.task("T1")
        self.ok("start", "T1")
        before = self.raw_events()
        procs = [subprocess.Popen(self.argv("note", "--kind", "k", "--text", "note-%02d " % i + "x" * 20000),
                                  cwd=self.home, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
                 for i in range(20)]
        for p in procs:
            out, err = p.communicate(timeout=120)
            self.assertEqual(p.returncode, 0, (out, err))

        self.assertTrue(self.raw_events().startswith(before))
        notes = [e for e in self.events() if e["event"] == "note"]  # events() parses every line
        self.assertEqual(sorted(e["text"] for e in notes), ["note-%02d " % i + "x" * 20000 for i in range(20)])
        self.assert_state_matches_events()
        self.assertEqual(self.header("updated"), self.events()[-1]["time"])

    def test_R1_AC6_a_deleted_state_is_rebuilt_the_same(self):
        self.ok("init")
        self.ok("set", "scale", "L")
        self.ok("set", "attempt", "2")
        self.ok("set", "fix-round", "1")
        self.ok("set", "panes", "p1=planner, p2=verifier")
        self.ok("set", "next", "start T2")
        self.ok("repo", "api", "--branch", "factory/t", "--base", self.sha, "--approved-tree", "f" * 40)
        self.ok("phase", "build")
        self.task("T1", "--model", "sonnet/high", "--title", "first")
        self.task("T2", "--after", "T1", "--parallel", "yes")
        self.task("T3")
        self.ok("card", "--role", "planner")
        self.ok("start", "T1", "--model", "sonnet", "--session", "s1")
        self.ok("ask", "T3", "--kind", "question", "--text", "which?")
        self.ok("retire", "T1", "--by", "T3", "--reason", "merged into T3")
        before = self.state()

        os.remove(self.state_path)
        self.ok("note", "--kind", "k", "--text", "rebuild")

        def without_updated(text):
            return [line for line in text.split("\n") if not line.startswith("updated:")]
        self.assertEqual(without_updated(self.state()), without_updated(before))


class Phases(Home):

    def test_R3_AC4_every_phase_change_is_an_event_including_the_return_from_verify(self):
        self.ok("init")
        current = "spec"
        for target in ("build", "simplify", "verify", "build"):
            events = self.added("phase", target, "--reason", "to " + target)
            self.assertEqual(len(events), 1, events)
            e = events[0]
            self.assert_common(e)
            self.assertEqual((e["event"], e["card"], e["from"], e["to"], e["actor"], e["reason"]),
                             ("phase", "-", current, target, "orchestrator", "to " + target))
            self.assertEqual(self.header("phase"), target)
            current = target


class Log(Home):

    def setUp(self):
        super().setUp()
        # Built inside the tests' setup so that every test below reads the same history.
        self.ok("init")
        self.ok("phase", "build", "--reason", "plan accepted")
        self.task("T1")
        self.task("T2", "--after", "T1")
        self.ok("set", "next", "start T1")
        self.ok("start", "T1")
        self.ok("note", "--kind", "k", "--text", "memo")
        self.ok("note", "--card", "T1", "--kind", "k", "--text", "card memo")
        self.ok("retire", "T1", "--reason", "replanned after review")

    def lines(self, *args):
        before = self.snapshot()
        out = self.ok("log", *args).stdout
        self.assertEqual(self.snapshot(), before, "log must not write")
        return [line for line in out.split("\n") if line.strip()]

    def assert_lines(self, lines, events):
        self.assertEqual(len(lines), len(events), "\n".join(lines))
        for line, e in zip(lines, events):
            self.assertTrue(line.startswith(e["time"]), (line, e))
            move = [e["event"]]
            if e["from"] != e["to"]:
                move += [e["from"], "->", e["to"]]
            else:
                self.assertNotIn("->", line)
            at = len(e["time"])
            for part in [e["card"]] + move + [e["actor"]] + ([e["reason"]] if e["reason"] else []):
                found = line.find(part, at)
                self.assertGreaterEqual(found, 0, "%r missing or out of order in %r" % (part, line))
                at = found + len(part)
            # the card comes straight after the time
            self.assertEqual(line[len(e["time"]):].split()[0], e["card"], line)

    def test_R11_AC1_log_prints_one_line_per_event_in_file_order_without_set(self):
        events = self.events()
        self.assertTrue(any(e["event"] == "set" for e in events))
        self.assert_lines(self.lines(), [e for e in events if e["event"] != "set"])

    def test_R11_AC1_log_all_includes_set_events(self):
        self.assert_lines(self.lines("--all"), self.events())

    def test_R11_AC1_log_card_prints_only_that_card(self):
        mine = [e for e in self.events() if e["card"] == "T1"]
        self.assertGreaterEqual(len(mine), 4)  # created, started, note, retired
        self.assert_lines(self.lines("--card", "T1"), mine)


class UnknownFormat(Home):

    def test_R12_AC1_an_unknown_format_is_refused_and_nothing_changes(self):
        put(self.state_path, OLD_STATE.replace("\nphase: build", "\nformat: 7\nphase: build"))
        for step in [("phase", "verify"), ("set", "scale", "S"), ("repo", "api", "--branch", "b"),
                     ("note", "--kind", "k", "--text", "x"), ("card", "--role", "planner"),
                     ("task", "T3", "--repo", "api", "--reqs", "R1-AC1", "--role", "implementer", "--owns", "c/*"),
                     ("cards",), ("log",)]:
            with self.subTest(command=step[0]):
                line = self.refused(*step)
                self.assertIn(UNKNOWN_FORMAT, line)
                self.assertIn("7", line)
                self.assertFalse(os.path.exists(self.events_path))


class OldFormat(Home):

    topic_name = "old-topic"

    def test_R12_AC5_every_command_but_migrate_points_to_migrate_and_writes_nothing(self):
        put(self.state_path, OLD_STATE)
        put(os.path.join(self.topic, "LOG.md"), "# LOG\n")
        work = os.path.join(self.topic, "work", "T2-implementer.md")
        put(work, "STATUS: DONE\n")
        plan = os.path.join(self.topic, "work", "P1-planner.md")
        put(plan, PLAN)
        steps = [
            ("phase", "verify"),
            ("set", "scale", "S"),
            ("repo", "api", "--branch", "factory/other"),
            ("note", "--kind", "k", "--text", "x"),
            ("plan", "--from", plan),
            ("task", "T3", "--repo", "api", "--reqs", "R1-AC1", "--role", "implementer", "--owns", "c/*"),
            ("card", "--role", "planner"),
            ("start", "T2"),
            ("return", "T2", "--work", work),
            ("gate", "T2", "--since", self.sha),
            ("merge", "T2", "--commit", self.sha),
            ("verify", "--work", work),
            ("retry", "T2", "--reason", "again"),
            ("retire", "T2", "--reason", "drop"),
            ("ask", "T2", "--kind", "question", "--text", "?"),
            ("answer", "T2", "--text", "!"),
            ("cards",),
            ("log",),
        ]
        for step in steps:
            with self.subTest(command=step[0]):
                line = self.refused(*step)
                self.assertIn("migrate", line)
                self.assertIn("old-topic", line)
                self.assertFalse(os.path.exists(self.events_path))


class Commands(Home):
    """R13-AC1: the topic-level commands, the events they leave and the `updated:` line."""

    def assert_updated(self, events):
        self.assertEqual(self.header("updated"), events[-1]["time"])

    def test_R13_AC1_init_makes_a_new_format_state_and_a_phase_event(self):
        self.assertFalse(os.path.exists(self.topic))
        self.ok("init")
        events = self.events()
        self.assertEqual(len(events), 1, events)
        e = events[0]
        self.assert_common(e)
        self.assertEqual((e["event"], e["card"], e["from"], e["to"], e["actor"]),
                         ("phase", "-", "-", "spec", "orchestrator"))
        for key, value in (("format", "2"), ("phase", "spec"), ("scale", "-"), ("attempt", "1"),
                           ("fix-round", "0"), ("panes", "-"), ("next", "-")):
            self.assertEqual(self.header(key), value, key)
        self.assertRegex(self.state(), r"(?m)^format: 2\nphase: spec$")
        self.assertEqual(len(re.findall(r"(?m)^format:", self.state())), 1)
        self.assertEqual(self.table("Repos"), [])
        self.assertEqual(self.table("Tasks"), [])
        self.assert_updated(events)

    def test_R13_AC1_init_refuses_a_topic_that_already_has_a_record(self):
        self.ok("init")
        self.ok("phase", "build")
        self.refused("init")
        os.remove(self.state_path)  # events.jsonl alone is still a record
        self.refused("init")

    def test_R13_AC1_phase_takes_exactly_the_template_values(self):
        self.ok("init")
        current = "spec"
        for target in PHASES[1:] + ("spec",):
            events = self.added("phase", target)
            self.assertEqual([(e["event"], e["from"], e["to"]) for e in events], [("phase", current, target)])
            self.assertEqual(self.header("phase"), target)
            self.assert_updated(events)
            current = target
        for unknown in ("done", "Build", "running"):
            with self.subTest(value=unknown):
                self.refused("phase", unknown)

    def test_R13_AC1_set_writes_each_of_the_five_lines(self):
        self.ok("init")
        for field, value in (("scale", "M"), ("attempt", "2"), ("fix-round", "1"),
                             ("next", "merge T1, then T2"), ("panes", "%1=planner, %2=verifier")):
            with self.subTest(field=field):
                events = self.added("set", field, value)
                self.assertEqual(len(events), 1, events)
                e = events[0]
                self.assert_common(e)
                self.assertEqual((e["event"], e["card"], e["from"], e["to"], e["field"], e["value"]),
                                 ("set", "-", "spec", "spec", field, value))
                self.assertEqual(self.header(field), value)
                self.assert_updated(events)

    def test_R13_AC1_repo_adds_a_row_and_leaves_one_set_per_changed_cell(self):
        self.ok("init")
        events = self.added("repo", "api", "--branch", "factory/t")
        self.assertEqual([(e["event"], e["card"], e["field"], e["value"]) for e in events],
                         [("set", "-", "repo.api.branch", "factory/t")])
        self.assertEqual(self.table("Repos"), [["api", "factory/t", "-", "-"]])
        self.assert_updated(events)

        events = self.added("repo", "api", "--base", self.sha, "--approved-tree", "a" * 40)
        self.assertEqual(sorted((e["event"], e["field"], e["value"]) for e in events),
                         [("set", "repo.api.approved-tree", "a" * 40), ("set", "repo.api.base", self.sha)])
        self.assertEqual(self.table("Repos"), [["api", "factory/t", self.sha, "a" * 40]])
        self.assert_updated(events)

        events = self.added("repo", "api", "--branch", "factory/t2", "--base", self.sha)
        self.assertEqual([(e["field"], e["value"]) for e in events], [("repo.api.branch", "factory/t2")])
        self.assertEqual(self.table("Repos"), [["api", "factory/t2", self.sha, "a" * 40]])

        events = self.added("repo", "web", "--branch", "factory/t")
        self.assertEqual([e["field"] for e in events], ["repo.web.branch"])
        self.assertEqual([r[0] for r in self.table("Repos")], ["api", "web"])

    def test_R13_AC1_note_leaves_a_note_event_and_moves_updated(self):
        self.ok("init")
        events = self.added("note", "--kind", "k", "--text", "x")
        self.assertEqual([e["event"] for e in events], ["note"])
        self.assertEqual(self.header("phase"), "spec")
        self.assert_updated(events)


if __name__ == "__main__":
    unittest.main()
