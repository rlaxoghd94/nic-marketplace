"""Acceptance tests for `ledger.py verify` and the `verification` of `ledger.py cards --json` (R1-AC1, R6, R13-AC1).

Each test builds a factory home with one real git repository on the topic branch factory/t, takes
implementation cards to `done` through the ledger's own commands and hands `verify` a verifier work file.

Run: python3 -m unittest discover -s scripts -p 'test_*.py'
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

ACS = ("R1-AC1", "R1-AC2", "R2-AC1", "R2-AC2", "R10-AC1")

SPEC = (
    "# Spec: t\n\nstatus: confirmed\n\n## Goal\n\nG.\n\n## Requirements\n\n"
    "### R1 First\n\n- R1-AC1: one — verify (api): manual\n- R1-AC2: two — verify (api): manual\n\n"
    "### R2 Second\n\n- R2-AC1: three — verify (api): manual\n- R2-AC2: four — verify (api): manual\n\n"
    "### R10 Tenth\n\n- R10-AC1: five — verify (api): manual\n\n"
    "## Open questions\n\n## Change log\n"
)

COMMON_KEYS = {"time", "topic", "card", "event", "from", "to", "actor", "reason"}
TIME = re.compile(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\.\d{3}Z")


def sh(cwd, *args):
    return subprocess.run(args, cwd=cwd, capture_output=True, text=True, check=True).stdout.strip()


def commit(repo, message):
    sh(repo, "git", "-c", "user.name=t", "-c", "user.email=t@example.invalid", "commit", "-q", "-m", message)


class Home(unittest.TestCase):
    """A home with one repository `api` on factory/t and a new-format topic `t` with no card yet."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = os.path.realpath(tmp.name)
        self.repo = os.path.join(self.home, "api")
        os.makedirs(self.repo)
        sh(self.repo, "git", "init", "-q", "-b", "main")
        self.put(os.path.join(self.repo, "a.txt"), "one\n")
        sh(self.repo, "git", "add", "-A")
        commit(self.repo, "init")
        self.base = self.head()
        sh(self.repo, "git", "switch", "-q", "-c", "factory/t")

        self.topic = os.path.join(self.home, ".the-factory", TOPIC)
        os.makedirs(os.path.join(self.topic, "work"))
        self.put(os.path.join(self.home, ".the-factory", "PROJECT.md"), PROJECT)
        self.put(os.path.join(self.topic, "spec.md"), SPEC)
        self.ok("init")
        self.ok("repo", "api", "--branch", "factory/t", "--base", self.base[:7])
        self.verifier_files = 0

    # ---- files ----

    def put(self, path, text):
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as f:
            f.write(text)

    def raw(self, name):
        path = os.path.join(self.topic, name)
        if not os.path.exists(path):
            return b""
        with open(path, "rb") as f:
            return f.read()

    def events(self, name=None, card=None):
        found = [json.loads(line) for line in self.raw("events.jsonl").decode("utf-8").splitlines()]
        return [e for e in found
                if (name is None or e["event"] == name) and (card is None or e["card"] == card)]

    def head(self):
        return sh(self.repo, "git", "rev-parse", "HEAD")

    # ---- the ledger ----

    def ledger(self, command, *args):
        out = subprocess.run([sys.executable, "-B", SCRIPT, command, self.home, TOPIC] + list(args),
                             capture_output=True, text=True, timeout=60, cwd=self.home)
        return out.returncode, out.stdout, out.stderr

    def ok(self, command, *args):
        code, out, err = self.ledger(command, *args)
        self.assertEqual(code, 0, "ledger.py %s %s -> %d\n%s%s" % (command, " ".join(args), code, out, err))
        return out

    def task(self, card, reqs, role="implementer", origin=None, title=None):
        args = [card, "--repo", "api", "--reqs", reqs, "--role", role, "--owns", "src/%s/*" % card]
        if origin:
            args += ["--origin", origin]
        if title:
            args += ["--title", title]
        self.ok("task", *args)

    def finish(self, card, role="implementer"):
        """start -> commit on the topic branch -> work file -> return -> gate -> merge."""
        self.ok("start", card)
        since = self.head()
        self.put(os.path.join(self.repo, "src", card, "f.txt"), card + "\n")
        sh(self.repo, "git", "add", "-A")
        commit(self.repo, card)
        work = os.path.join(self.topic, "work", "%s-%s.md" % (card, role))
        self.put(work, "STATUS: DONE\n")
        self.ok("return", card, "--work", work)
        self.ok("gate", card, "--since", since)
        self.ok("merge", card, "--commit", self.head())

    def done(self, card, reqs, role="implementer", origin=None):
        self.task(card, reqs, role=role, origin=origin)
        self.finish(card, role)

    def verifier(self, verdicts=None, status=None, head=None, drop=()):
        """A verifier work file over every AC of the spec; `verdicts` overrides PASS cells. Returns its path."""
        cells = {ac: "PASS" for ac in ACS}
        cells.update(verdicts or {})
        if status is None:
            if any("FAIL" in c for c in cells.values()):
                status = "FAIL"
            elif any("UNVERIFIED" in c for c in cells.values()):
                status = "INCOMPLETE"
            else:
                status = "PASS"
        rows = "".join("| %s | api | %s | `make test` -> seen |\n" % (ac, cells[ac])
                       for ac in ACS if ac not in drop)
        text = ("STATUS: %s\nRanges: api %s..%s\n## Acceptance criteria\n\n| AC | repo | verdict | evidence |\n"
                "| --- | --- | --- | --- |\n%s## Full checks\napi: `make test` -> pass\n## Notes\n"
                % (status, self.base[:7], (head or self.head())[:7], rows))
        self.verifier_files += 1
        path = os.path.join(self.topic, "work", "v%d-verifier.md" % self.verifier_files)
        self.put(path, text)
        return path

    def verify(self, verdicts=None, **kw):
        self.ok("verify", "--work", self.verifier(verdicts, **kw))

    def cards(self):
        return {c["id"]: c for c in json.loads(self.ok("cards", "--json"))}

    def mark(self, card):
        return self.cards()[card]["verification"]

    def verdicts(self, card):
        """The `verdicts` of each `verified` event of the card, in file order."""
        return [e["verdicts"] for e in self.events("verified", card)]


class VerifiedEvents(Home):
    def test_R1_AC1_verified_event_has_the_common_and_extra_keys(self):
        self.ok("set", "attempt", "3")
        self.ok("set", "fix-round", "1")
        self.done("T1", "R1-AC1")
        self.verify()
        events = self.events("verified")
        self.assertEqual(len(events), 1, events)
        e = events[0]
        self.assertEqual(set(e) & COMMON_KEYS, COMMON_KEYS, e)
        self.assertRegex(e["time"], "^%s$" % TIME.pattern)
        self.assertEqual((e["topic"], e["card"], e["from"], e["to"], e["actor"], e["reason"]),
                         (TOPIC, "T1", "done", "done", "orchestrator", ""))
        self.assertIs(type(e["attempt"]), int)
        self.assertIs(type(e["fix_round"]), int)
        self.assertEqual((e["attempt"], e["fix_round"]), (3, 1))
        self.assertEqual(e["verdicts"], {"R1-AC1": "PASS"})

    def test_R6_AC1_each_card_gets_only_its_own_ac(self):
        self.done("T1", "R1-AC1")
        self.done("T2", "R1-AC2")
        self.verify({"R1-AC2": "FAIL"})
        self.assertEqual(self.verdicts("T1"), [{"R1-AC1": "PASS"}])
        self.assertEqual(self.verdicts("T2"), [{"R1-AC2": "FAIL"}])
        self.assertEqual(len(self.events("verified")), 2)

    def test_R6_AC1_a_requirement_id_means_all_its_acs(self):
        self.done("T1", "R1")
        self.done("T2", "R1-AC1,R2")
        self.verify({"R1-AC2": "UNVERIFIED (not reached)", "R2-AC2": "FAIL"})
        # R1 is not a prefix match for R10-AC1.
        self.assertEqual(self.verdicts("T1"), [{"R1-AC1": "PASS", "R1-AC2": "UNVERIFIED"}])
        self.assertEqual(self.verdicts("T2"), [{"R1-AC1": "PASS", "R2-AC1": "PASS", "R2-AC2": "FAIL"}])

    def test_R6_AC1_every_done_card_that_holds_the_ac_including_a_test_writer(self):
        self.done("T1", "R1-AC1", role="test-writer")
        self.done("T2", "R1-AC1")
        self.verify()
        self.assertEqual(self.verdicts("T1"), [{"R1-AC1": "PASS"}])
        self.assertEqual(self.verdicts("T2"), [{"R1-AC1": "PASS"}])

    def test_R6_AC1_cards_that_are_not_done_get_nothing(self):
        self.done("T1", "R1-AC1")
        self.task("T2", "R1-AC1")             # ready
        self.task("T3", "R1-AC1")
        self.ok("start", "T3")                # running
        self.task("T4", "R1-AC1")
        self.ok("retire", "T4", "--reason", "replanned")
        self.verify()
        self.assertEqual([e["card"] for e in self.events("verified")], ["T1"])

    def test_R6_AC1_the_same_file_twice_adds_nothing(self):
        self.done("T1", "R1-AC1")
        self.done("T2", "R1-AC2")
        path = self.verifier({"R1-AC2": "FAIL"})
        self.ok("verify", "--work", path)
        events, state = self.raw("events.jsonl"), self.raw("STATE.md")
        self.ok("verify", "--work", path)
        self.assertEqual(self.raw("events.jsonl"), events)
        self.assertEqual(self.raw("STATE.md"), state)

    def test_R6_AC1_a_card_done_later_gets_its_event_and_the_others_no_second_one(self):
        self.done("T1", "R1-AC1")
        self.verify()
        self.done("T2", "R1-AC2")
        self.verify()
        self.assertEqual(len(self.verdicts("T1")), 1)
        self.assertEqual(self.verdicts("T2"), [{"R1-AC2": "PASS"}])

    def test_R6_AC1_a_new_fix_round_or_attempt_gets_a_new_event(self):
        self.done("T1", "R1-AC1")
        self.verify()
        self.ok("set", "fix-round", "1")
        self.verify()
        self.ok("set", "attempt", "2")
        self.verify()
        seen = [(e["attempt"], e["fix_round"]) for e in self.events("verified", "T1")]
        self.assertEqual(seen, [(1, 0), (1, 1), (2, 1)])

    def refused(self, path):
        events, state = self.raw("events.jsonl"), self.raw("STATE.md")
        code, out, err = self.ledger("verify", "--work", path)
        self.assertEqual(code, 1, out + err)
        self.assertEqual(err, "")
        self.assertEqual(len(out.strip().splitlines()), 1, out)
        self.assertEqual(self.raw("events.jsonl"), events)
        self.assertEqual(self.raw("STATE.md"), state)
        self.assertEqual(self.events("verified"), [])

    def test_R6_AC1_refused_when_the_named_file_does_not_pass_check_verify(self):
        self.done("T1", "R1-AC1")
        bad = [self.verifier({"R1-AC1": "FAIL"}, status="PASS"),
               self.verifier(drop=("R2-AC1",)),
               self.verifier(head=self.base),
               self.verifier(status="RUNNING")]
        self.verifier()                       # a newer file that does pass: --work is the one checked
        for path in bad:
            with self.subTest(file=os.path.basename(path)):
                self.refused(path)

    def test_R13_AC1_verify_records_the_event_and_stamps_updated(self):
        self.done("T1", "R1-AC1")
        count = len(self.events())
        self.verify()
        added = self.events()[count:]
        self.assertIn("verified", [e["event"] for e in added])
        updated = re.findall(r"^updated:[ \t]*(.*?)\s*$", self.raw("STATE.md").decode("utf-8"), flags=re.M)
        self.assertEqual(len(updated), 1, updated)
        self.assertIn(updated[0], [e["time"] for e in added])


class FailedCards(Home):
    def test_R6_AC2_a_failed_verification_does_not_reopen_the_card(self):
        self.done("T1", "R1-AC1")
        self.verify({"R1-AC1": "FAIL"})
        self.assertEqual(self.cards()["T1"]["state"], "done")
        moves = [e for e in self.events(card="T1") if e["from"] != e["to"]]
        self.assertEqual(moves[-1]["event"], "merged", moves)
        row = next(line for line in self.raw("STATE.md").decode("utf-8").splitlines() if line.startswith("| T1 "))
        self.assertEqual(row.split("|")[9].strip(), "done", row)

    def test_R6_AC2_the_fix_card_records_origin_and_title(self):
        self.done("T1", "R1-AC1")
        self.done("T2", "R1-AC2")
        self.verify({"R1-AC1": "FAIL", "R1-AC2": "FAIL"})
        title = "R1: 빈 입력에서 500이 남 (src/x.py:3)"
        self.task("T3", "R1-AC1,R1-AC2", origin="T1,T2", title=title)
        self.task("T4", "R1-AC1", title="cause unknown")
        created = self.events("created", "T3")[0]
        self.assertEqual(created["origin"], ["T1", "T2"])
        self.assertEqual(created["title"], title)
        self.assertEqual(self.events("created", "T4")[0]["origin"], [])
        cards = self.cards()
        self.assertEqual((cards["T3"]["origin"], cards["T3"]["title"]), (["T1", "T2"], title))


class Verification(Home):
    KEYS = {"mark", "attempt", "fix_round", "fix_card"}

    def assertMark(self, card, mark, attempt, fix_round, fix_card=""):
        self.assertEqual(self.mark(card),
                         {"mark": mark, "attempt": attempt, "fix_round": fix_round, "fix_card": fix_card})

    def test_R6_AC3_none_before_any_verified_event(self):
        self.done("T1", "R1-AC1")
        self.task("T2", "R1-AC2")
        self.ok("card", "--role", "verifier")
        cards = self.cards()
        for card in ("T1", "T2", "V1"):
            with self.subTest(card=card):
                v = cards[card]["verification"]
                self.assertEqual(set(v), self.KEYS)
                self.assertEqual((v["mark"], v["fix_card"]), ("none", ""))

    def test_R6_AC3_passed_unverified_and_failed(self):
        self.ok("set", "attempt", "2")
        self.done("T1", "R1-AC1")
        self.done("T2", "R2")          # one PASS, one UNVERIFIED
        self.done("T3", "R1")          # one PASS, one FAIL
        self.verify({"R2-AC2": "UNVERIFIED (no browser)", "R1-AC2": "FAIL"})
        self.done("T4", "R1-AC2")      # only now: UNVERIFIED next to nothing else
        self.ok("set", "fix-round", "1")
        self.verify({"R2-AC2": "UNVERIFIED", "R1-AC2": "UNVERIFIED"})
        self.assertMark("T1", "passed", 2, 1)
        self.assertMark("T2", "unverified", 2, 1)
        self.assertMark("T3", "failed", 2, 0)
        self.assertMark("T4", "unverified", 2, 1)

    def test_R6_AC3_without_a_fail_the_newest_event_decides(self):
        self.done("T1", "R1-AC1")
        self.done("T2", "R1-AC2")
        self.verify({"R1-AC1": "UNVERIFIED"})
        self.assertEqual((self.mark("T1")["mark"], self.mark("T2")["mark"]), ("unverified", "passed"))
        self.ok("set", "fix-round", "1")
        self.verify({"R1-AC2": "UNVERIFIED"})
        self.assertMark("T1", "passed", 1, 1)
        self.assertMark("T2", "unverified", 1, 1)

    def test_R6_AC3_failed_stays_after_the_fix_card_passes(self):
        self.ok("set", "attempt", "2")
        self.done("T1", "R1-AC1")
        self.verify({"R1-AC1": "FAIL"})
        self.assertMark("T1", "failed", 2, 0)
        self.done("T2", "R1-AC1", origin="T1")
        self.ok("set", "fix-round", "1")
        self.verify()
        self.assertEqual(self.verdicts("T1"), [{"R1-AC1": "FAIL"}, {"R1-AC1": "PASS"}])
        self.assertMark("T1", "failed", 2, 0, fix_card="T2")
        self.assertMark("T2", "passed", 2, 1)

    def test_R6_AC3_a_fail_after_a_pass_carries_the_fail_events_round(self):
        self.done("T1", "R1-AC1")
        self.verify()
        self.ok("set", "fix-round", "1")
        self.verify({"R1-AC1": "FAIL"})
        self.ok("set", "fix-round", "2")
        self.verify()
        self.assertMark("T1", "failed", 1, 1)

    def test_R6_AC3_fix_card_is_the_newest_card_that_names_it_in_origin(self):
        self.done("T1", "R1-AC1")
        self.done("T2", "R1-AC2")
        self.task("T11", "R2")
        self.task("T20", "R1-AC1", origin="T11")   # T11 is not T1
        self.assertEqual(self.mark("T1")["fix_card"], "")
        self.task("T9", "R1-AC1", origin="T1")     # made before T4: the order of creation, not of ids
        self.task("T4", "R1-AC1,R1-AC2", origin="T2,T1")
        self.assertEqual(self.mark("T1")["fix_card"], "T4")
        self.assertEqual(self.mark("T2")["fix_card"], "T4")
        self.task("T5", "R1-AC2", origin="T2")
        self.assertEqual(self.mark("T1")["fix_card"], "T4")
        self.assertEqual(self.mark("T2")["fix_card"], "T5")
        self.assertEqual(self.mark("T11")["fix_card"], "T20")
        self.assertEqual(self.mark("T5")["fix_card"], "")


if __name__ == "__main__":
    unittest.main()
