"""Acceptance tests for `ledger.py migrate`. Each test hand-writes an old-format topic in a temporary factory home,
converts it through the command line and looks at the exit code, the output and the files of the topic folder.

Run: python3 -m unittest discover -s scripts -p 'test_*.py'
"""
import json
import os
import re
import subprocess
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone

HERE = os.path.dirname(os.path.abspath(__file__))
SCRIPT = os.path.join(HERE, "ledger.py")

TOPIC = "t"
COLS = ["id", "repo", "reqs", "agent", "model/effort", "owns", "after", "parallel", "status", "merged", "work"]
COMMON = {"time", "topic", "card", "event", "from", "to", "actor", "reason"}
CREATED_KEYS = {"kind", "role", "title", "repo", "reqs", "owns", "after", "parallel", "model", "origin"}
MIGRATED_KEYS = {"from_format", "to_format", "phase", "scale", "attempt", "fix-round", "panes", "next", "repos"}
NOT_MERGED = "병합 기록 없음"

PROJECT = (
    "# 프로젝트 프로필\n\nlanguage: ko\n\n## 저장소\n\n"
    "| repo | path | default-branch | format | lint | test | build | test-paths |\n"
    "| --- | --- | --- | --- | --- | --- | --- | --- |\n"
    "| api | api | main | UNKNOWN | UNKNOWN | make test | UNKNOWN | test/** |\n"
    "| web | web | main | UNKNOWN | UNKNOWN | make test | UNKNOWN | test/** |\n"
)

HEADER = {
    "scale": "M",
    "attempt": "2",
    "fix-round": "1",
    "panes": "block:01a2-aaaa=t3-implementer, block:01a2-bbbb=v1-verifier",
    "next": "T3 반환을 기다림: wt/T3, 그 뒤 `check.py task T3` 실행 (pane 닫기, usage record)",
}

REPOS = [
    {"repo": "api", "branch": "factory/t", "base": "705522103acd8a4e05ba02e77e05468060bdcdae", "approved-tree": "-"},
    {"repo": "web", "branch": "factory/t-web", "base": "d71eb3a", "approved-tree": "0123456789ab"},
]


def row(card, status, merged="-", after="-", agent="implementer", model="sonnet/high", repo="api",
        reqs=None, owns=None, parallel="no"):
    return {"id": card, "repo": repo, "reqs": reqs or "R%s-AC1" % card[1:], "agent": agent,
            "model/effort": model, "owns": owns or "src/%s/**" % card.lower(), "after": after,
            "parallel": parallel, "status": status, "merged": merged, "work": "-"}


def line(r):
    return "| %s |" % " | ".join(r[c] for c in COLS)


# Rows the orchestrator moved to LOG.md. T3 is also in STATE.md with other values; the STATE.md row wins.
MOVED = [
    row("T1", "done", merged="yes", agent="test-writer", model="sonnet/medium", parallel="yes",
        reqs="R1-AC1,R2", owns="tests/test_a.py, tests/test_b.py"),
    row("T2", "done", merged="-"),
]
STALE_T3 = row("T3", "todo", owns="stale/**")

ROWS = [
    row("T3", "running", after="T1"),
    row("T4", "done", merged="yes", repo="web"),
    row("T5", "done", merged="no"),
    row("T6", "blocked", model="opus/medium"),
    row("T7", "retired"),
    row("T8", "todo", after="T1,T2,T4"),   # every predecessor done, two of them only in LOG.md
    row("T9", "todo", after="T4,T3"),      # one predecessor still running
    row("T10", "todo"),                    # no predecessor
    row("T11", "todo", after="T6"),        # predecessor blocked
    row("T12", "todo", after="T10"),       # predecessor itself only becomes `ready`
]

ORDER = [r["id"] for r in MOVED] + [r["id"] for r in ROWS]
BY_ID = {r["id"]: r for r in MOVED + ROWS}
NEW_STATUS = {"T1": "done", "T2": "done", "T3": "running", "T4": "done", "T5": "done", "T6": "problem",
              "T7": "retired", "T8": "ready", "T9": "waiting", "T10": "ready", "T11": "waiting",
              "T12": "waiting"}


def old_state(phase):
    head = "# STATE: %s\n\nphase: %s\n" % (TOPIC, phase)
    head += "".join("%s: %s\n" % (k, HEADER[k]) for k in ("scale", "attempt", "fix-round", "panes", "next"))
    head += "updated: 2026-12-31T23:59:59Z\n"
    repos = "\n## Repos\n\nOnly repositories this topic changes.  \n\n| repo | branch | base | approved-tree |\n" \
            "| --- | --- | --- | --- |\n"
    repos += "".join("| %(repo)s | %(branch)s | %(base)s | %(approved-tree)s |\n" % r for r in REPOS)
    tasks = "\n## Tasks\n\n| %s |\n|%s\n" % (" | ".join(COLS), " --- |" * len(COLS))
    tasks += "".join(line(r) + "\n" for r in ROWS)
    comment = ("\n<!--\nWritten only by the main session.\n"
               "status: todo | running | done | blocked | retired\n"
               "Keep this file to one screen: move `done` + merged rows to LOG.md.\n-->\n")
    return head + repos + tasks + comment


LOG = (
    "2026-12-30T10:00:00Z spec topic created\n"
    + line(MOVED[0]) + "\n"
    + "2026-12-30T11:00:00+0900 build T2 merged | 손으로 적은 메모 |\n"
    + line(STALE_T3) + "\n"
    + line(MOVED[1]) + "\n"
    + "자유 형식의 마지막 줄, 줄바꿈 없음"
)

OTHER_FILES = {
    "usage.jsonl": '{"agent": "t1-test-writer", "cost": 0.5}\n',
    "spec.md": "# Spec: t\n\nstatus: confirmed\n\n## Requirements\n\n### R1 First\n\n- R1-AC1: one\n",
    "attempts/1.md": "# Attempt 1: t\n\ndecision: changes-requested\n",
    "work/T1-test-writer.md": "STATUS: DONE\n",
    "work/T2-implementer.md": "STATUS: DONE\n",
}


def put(path, text):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb") as f:
        f.write(text.encode("utf-8"))


def table(text, heading):
    """The data rows of the table under `## heading`, as dicts by column name."""
    section = re.split(r"(?m)^## %s\s*$" % heading, text)[1]
    section = re.split(r"(?m)^(?:## |<!--)", section)[0]
    rows = [[c.strip() for c in l.strip().strip("|").split("|")]
            for l in section.splitlines() if l.startswith("|")]
    return [dict(zip(rows[0], r)) for r in rows[2:]]


def header_value(text, key):
    top = re.split(r"(?m)^## ", text)[0]
    found = re.findall(r"(?m)^%s: (.*)$" % re.escape(key), top)
    if len(found) != 1:
        raise AssertionError("expected one `%s:` line, found %r" % (key, found))
    return found[0]


class OldTopic(unittest.TestCase):
    PHASE = "build"

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = os.path.realpath(tmp.name)
        self.topic = os.path.join(self.home, ".the-factory", TOPIC)
        put(os.path.join(self.home, ".the-factory", "PROJECT.md"), PROJECT)
        put(self.path("STATE.md"), old_state(self.PHASE))
        put(self.path("LOG.md"), LOG)
        for name, text in OTHER_FILES.items():
            put(self.path(name), text)

    def path(self, name):
        return os.path.join(self.topic, *name.split("/"))

    def read(self, name):
        with open(self.path(name), "rb") as f:
            return f.read()

    def text(self, name):
        return self.read(name).decode("utf-8")

    def tree(self):
        """Every file of the topic folder -> its bytes."""
        out = {}
        for base, _, names in os.walk(self.topic):
            for n in names:
                rel = os.path.relpath(os.path.join(base, n), self.topic).replace(os.sep, "/")
                out[rel] = self.read(rel)
        return out

    def run_ledger(self, command, *args):
        return subprocess.run([sys.executable, "-B", SCRIPT, command, self.home, TOPIC, *args],
                              cwd=self.home, capture_output=True, text=True, encoding="utf-8")

    def ok(self, command, *args):
        p = self.run_ledger(command, *args)
        self.assertEqual(p.returncode, 0, "%s %s\nstdout: %s\nstderr: %s" % (command, args, p.stdout, p.stderr))
        return p.stdout

    def note(self):
        self.ok("note", "--kind", "correction", "--text", "확인")

    def events(self):
        return [json.loads(l) for l in self.text("events.jsonl").splitlines()]

    def created(self):
        return {e["card"]: e for e in self.events() if e["event"] == "created"}


class Events(OldTopic):
    def test_R1_AC1_migrated_event_has_common_and_extra_keys(self):
        self.ok("migrate")
        e = self.events()[0]
        self.assertEqual(e["event"], "migrated")
        self.assertLessEqual(COMMON | MIGRATED_KEYS, set(e))
        self.assertEqual((e["topic"], e["card"], e["actor"], e["reason"]), (TOPIC, "-", "migrate", ""))
        self.assertEqual((e["from"], e["to"]), (self.PHASE, self.PHASE))
        self.assertRegex(e["time"], r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d\.\d{3}Z$")
        self.assertIs(type(e["from_format"]), int)
        self.assertIs(type(e["to_format"]), int)
        self.assertEqual((e["from_format"], e["to_format"]), (1, 2))
        self.assertEqual(e["phase"], self.PHASE)
        for key, value in HEADER.items():
            self.assertEqual(e[key], value, key)
        self.assertEqual(e["repos"], REPOS)

    def test_R1_AC1_migrate_created_events_have_common_and_extra_keys(self):
        self.ok("migrate")
        created = self.created()
        self.assertEqual(set(created), set(ORDER))
        for card, e in created.items():
            old = BY_ID[card]
            with self.subTest(card=card):
                self.assertLessEqual(COMMON | CREATED_KEYS, set(e))
                self.assertEqual((e["topic"], e["actor"], e["from"]), (TOPIC, "migrate", "-"))
                self.assertRegex(e["time"], r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d\.\d{3}Z$")
                self.assertEqual((e["kind"], e["title"], e["origin"]), ("task", "", []))
                self.assertEqual(e["role"], old["agent"])
                self.assertEqual(e["model"], old["model/effort"])
                self.assertEqual(e["repo"], old["repo"])
                self.assertEqual(e["owns"], old["owns"])
                self.assertEqual(e["parallel"], old["parallel"])
                self.assertEqual(e["reqs"], old["reqs"].split(","))
                self.assertEqual(e["after"], [] if old["after"] == "-" else old["after"].split(","))


class Statuses(OldTopic):
    def test_R12_AC2_status_mapping(self):
        self.ok("migrate")
        self.assertEqual({c: e["to"] for c, e in self.created().items()}, NEW_STATUS)
        self.assertEqual({r["id"]: r["status"] for r in table(self.text("STATE.md"), "Tasks")}, NEW_STATUS)
        cards = json.loads(self.ok("cards", "--json"))
        self.assertEqual({c["id"]: c["state"] for c in cards}, NEW_STATUS)

    def test_R12_AC2_only_one_migrated_and_one_created_per_row(self):
        self.ok("migrate")
        events = self.events()
        self.assertEqual(len(events), 1 + len(ORDER))
        self.assertEqual([e["event"] for e in events], ["migrated"] + ["created"] * len(ORDER))
        self.assertEqual({e["actor"] for e in events}, {"migrate"})

    def test_R12_AC3_rows_moved_to_log_become_cards(self):
        self.ok("migrate")
        # LOG.md-only rows in file order, then the STATE.md rows in table order.
        self.assertEqual([e["card"] for e in self.events()[1:]], ORDER)
        self.assertEqual([r["id"] for r in table(self.text("STATE.md"), "Tasks")], ORDER)
        t1 = self.created()["T1"]
        self.assertEqual((t1["to"], t1["role"], t1["reqs"], t1["owns"]),
                         ("done", "test-writer", ["R1-AC1", "R2"], "tests/test_a.py, tests/test_b.py"))
        # The STATE.md row wins over the LOG.md row with the same id.
        t3 = self.created()["T3"]
        self.assertEqual((t3["to"], t3["owns"]), ("running", "src/t3/**"))

    def test_R12_AC3_done_rows_stay_done_and_unmerged_ones_say_so(self):
        self.ok("migrate")
        created = self.created()
        expected = {"T1": "", "T2": NOT_MERGED, "T4": "", "T5": NOT_MERGED}
        for card, reason in expected.items():
            with self.subTest(card=card):
                self.assertEqual((created[card]["to"], created[card]["reason"]), ("done", reason))
        for card in set(ORDER) - set(expected):
            with self.subTest(card=card):
                self.assertNotIn(NOT_MERGED, created[card]["reason"])
        merged = {r["id"]: r["merged"] for r in table(self.text("STATE.md"), "Tasks")}
        self.assertEqual({c: merged[c] for c in expected}, {"T1": "yes", "T2": "-", "T4": "yes", "T5": "-"})

    def test_R12_AC3_running_row_is_running_without_started_event(self):
        self.ok("migrate")
        self.assertEqual(self.created()["T3"]["to"], "running")
        self.assertEqual([e for e in self.events() if e["event"] == "started"], [])


class Dropped(OldTopic):
    PHASE = "dropped"

    def test_R12_AC2_dropped_topic_is_converted(self):
        self.ok("migrate")
        self.assertEqual(len(self.events()), 1 + len(ORDER))
        self.assertEqual(self.events()[0]["phase"], "dropped")
        state = self.text("STATE.md")
        self.assertEqual(header_value(state, "format"), "2")
        self.assertEqual(header_value(state, "phase"), "dropped")
        self.assertEqual({c: e["to"] for c, e in self.created().items()}, NEW_STATUS)


class Files(OldTopic):
    def test_R12_AC4_original_state_is_copied_byte_for_byte(self):
        before = self.read("STATE.md")
        self.ok("migrate")
        self.assertEqual(self.read("STATE.v1.md"), before)

    def test_R12_AC4_other_files_are_untouched(self):
        def others():
            return {n: b for n, b in self.tree().items()
                    if n in ("LOG.md", "usage.jsonl", "spec.md") or n.startswith(("attempts/", "work/"))}
        before = others()
        self.ok("migrate")
        self.assertEqual(others(), before)

    def test_R12_AC4_new_state_keeps_the_old_values(self):
        self.ok("migrate")
        state = self.text("STATE.md")
        self.assertEqual(header_value(state, "format"), "2")
        self.assertEqual(header_value(state, "phase"), self.PHASE)
        for key, value in HEADER.items():
            self.assertEqual(header_value(state, key), value, key)
        self.assertEqual(table(state, "Repos"), REPOS)

    def test_R12_AC4_second_run_changes_nothing_and_says_so(self):
        self.ok("migrate")
        before = self.tree()
        out = self.ok("migrate")
        self.assertEqual(len(out.strip().splitlines()), 1, out)
        self.assertIn("형식", out)
        self.assertEqual(self.tree(), before)

    def test_R13_AC1_migrate_records_events_and_sets_updated(self):
        start = datetime.now(timezone.utc) - timedelta(seconds=2)
        self.ok("migrate")
        end = datetime.now(timezone.utc) + timedelta(seconds=2)
        events = self.events()
        self.assertEqual({e["event"] for e in events}, {"migrated", "created"})
        for e in events:
            when = datetime.strptime(e["time"], "%Y-%m-%dT%H:%M:%S.%fZ").replace(tzinfo=timezone.utc)
            self.assertTrue(start <= when <= end, e["time"])
        updated = header_value(self.text("STATE.md"), "updated")
        self.assertEqual(updated[:19], events[-1]["time"][:19])

    def test_R14_AC1_old_log_stays_through_later_commands(self):
        before = self.read("LOG.md")
        self.ok("migrate")
        self.assertEqual(self.read("LOG.md"), before)
        self.note()
        self.ok("phase", "verify")
        self.ok("set", "next", "검증")
        self.ok("retry", "T6", "--reason", "다시")
        self.ok("start", "T6")
        self.ok("retire", "T9", "--reason", "필요 없음")
        self.assertEqual(self.read("LOG.md"), before)

    def test_R14_AC1_migrate_does_not_create_a_log(self):
        os.remove(self.path("LOG.md"))
        self.ok("migrate")
        self.note()
        self.assertFalse(os.path.exists(self.path("LOG.md")))


class Rebuild(OldTopic):
    def test_R1_AC6_deleted_state_of_a_converted_topic_is_rebuilt(self):
        def without_updated():
            return [l for l in self.text("STATE.md").split("\n") if not l.startswith("updated:")]
        self.ok("migrate")
        before = without_updated()
        os.remove(self.path("STATE.md"))
        self.note()
        self.assertEqual(without_updated(), before)


class Runs(OldTopic):
    def started(self, card):
        return [e for e in self.events() if e["event"] == "started" and e["card"] == card]

    def give_back(self, card):
        """Return a run that left no work file, which puts the card back to `ready`."""
        out = self.ok("return", card, "--work", self.path("work/%s-implementer.md" % card))
        self.assertEqual(out.strip().splitlines()[-1], "%s ready" % card)

    def test_R2_AC3_card_running_at_conversion_counts_one_more_run(self):
        self.ok("migrate")
        self.give_back("T3")
        self.ok("start", "T3")
        self.assertEqual([e["run"] for e in self.started("T3")], [2])
        self.give_back("T3")
        self.ok("start", "T3")
        self.assertEqual([e["run"] for e in self.started("T3")], [2, 3])

    def test_R2_AC3_cards_not_running_at_conversion_start_at_one(self):
        self.ok("migrate")
        self.ok("start", "T10")
        self.assertEqual([e["run"] for e in self.started("T10")], [1])
        self.ok("retry", "T6", "--reason", "다시")
        self.ok("start", "T6")
        self.assertEqual([e["run"] for e in self.started("T6")], [1])


if __name__ == "__main__":
    unittest.main()
