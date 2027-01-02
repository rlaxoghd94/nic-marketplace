"""Tests for check.py. Each test builds a factory home with one real git repository and runs a gate on it.

Run: python3 -m unittest discover -s scripts -p 'test_*.py'
"""
import os
import subprocess
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
SCRIPT = os.path.join(HERE, "check.py")
sys.path.insert(0, HERE)
import check  # noqa: E402

TOPIC = "t"

PROJECT = {
    "en": "# Project profile\n\nlanguage: en\n\n## Repos\n\n"
          "| repo | path | default-branch | format | lint | test | build | test-paths |\n"
          "| --- | --- | --- | --- | --- | --- | --- | --- |\n"
          "| api | api | main | UNKNOWN | UNKNOWN | make test | UNKNOWN | test/** |\n",
    "ko": "# 프로젝트 프로필\n\nlanguage: ko\n\n## 저장소\n\n"
          "| repo | path | default-branch | format | lint | test | build | test-paths |\n"
          "| --- | --- | --- | --- | --- | --- | --- | --- |\n"
          "| api | api | main | UNKNOWN | UNKNOWN | make test | UNKNOWN | test/** |\n",
}

SPEC = {
    "en": "# Spec: t\n\nstatus: confirmed\n\n## Goal\n\nG.\n\n## Requirements\n\n### R1 First\n\n"
          "- R1-AC1: one — verify (api): `make test` -> ok\n- R1-AC2: two — verify (api): `make lint` -> ok\n\n"
          "### R2 Second\n\n- R2-AC1: three — verify (api): manual\n\n"
          "## Open questions\n\n## Change log\n\n- 2026-12-01 interview: added (R1-AC1)\n",
    "ko": "# Spec: t\n\nstatus: confirmed\n\n## 목표\n\n목표.\n\n## 요구사항\n\n### R1 첫째\n\n"
          "- R1-AC1: 하나 — verify (api): `make test` -> ok\n- R1-AC2: 둘 — verify (api): `make lint` -> ok\n\n"
          "### R2 둘째\n\n- R2-AC1: 셋 — verify (api): 수동\n\n"
          "## 미해결 질문\n\n## 변경 이력\n\n- 2026-12-01 interview: 추가 (R1-AC1)\n",
}

STATE = """# STATE: t

format: 2
phase: verify
scale: S
attempt: 2
fix-round: 0

## Repos

| repo | branch | base | approved-tree |
| --- | --- | --- | --- |
| api | factory/t | {base} | - |

## Tasks

| id | repo | reqs | agent | model/effort | owns | after | parallel | status | merged | work |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| T1 | api | R1-AC1 | implementer | sonnet/high | src/* | - | no | done | yes | work/T1-implementer.md |
"""

ROWS = [
    ("R1-AC1", "api", "PASS", "`make test | tail -1` -> ok"),
    ("R1-AC2", "api", "PASS", "`make lint` -> 0 problems"),
    ("R2-AC1", "api", "PASS", "page shows the banner"),
]

HEADINGS = {
    "en": {"ac": "Acceptance criteria", "evidence": "evidence", "summary": "Summary", "title": "Attempt"},
    "ko": {"ac": "인수 기준", "evidence": "근거", "summary": "요약", "title": "시도"},
}


def sh(cwd, *args):
    return subprocess.run(args, cwd=cwd, capture_output=True, text=True, check=True).stdout.strip()


def commit(repo, message):
    sh(repo, "git", "-c", "user.name=t", "-c", "user.email=t@example.invalid", "commit", "-q", "-m", message)


def ac_table(rows, lang):
    h = HEADINGS[lang]
    lines = ["## " + h["ac"], "", "| AC | repo | verdict | %s |" % h["evidence"], "| --- | --- | --- | --- |"]
    return "\n".join(lines + ["| %s |" % " | ".join(r) for r in rows]) + "\n"


def make_old(path):
    """Take the `format:` line out of a STATE.md: what a topic looked like before the new format."""
    with open(path, encoding="utf-8") as f:
        text = f.read()
    with open(path, "w", encoding="utf-8") as f:
        f.write(text.replace("format: 2\n", ""))


class Home(unittest.TestCase):
    """A workspace home with one repository `api` on factory/t, a verifier work file and a report, all consistent."""

    LANG = "en"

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
        self.base = sh(self.repo, "git", "rev-parse", "HEAD")
        sh(self.repo, "git", "switch", "-q", "-c", "factory/t")
        self.put(os.path.join(self.repo, "a.txt"), "two\n")
        sh(self.repo, "git", "add", "-A")
        commit(self.repo, "change")
        self.head = sh(self.repo, "git", "rev-parse", "HEAD")
        self.tree = sh(self.repo, "git", "rev-parse", "HEAD^{tree}")

        self.topic = os.path.join(self.home, ".the-factory", TOPIC)
        os.makedirs(os.path.join(self.topic, "work"))
        os.makedirs(os.path.join(self.topic, "attempts"))
        self.put(os.path.join(self.home, ".the-factory", "PROJECT.md"), PROJECT[self.LANG])
        self.put(os.path.join(self.topic, "spec.md"), SPEC[self.LANG])
        self.put(os.path.join(self.topic, "STATE.md"), STATE.format(base=self.base[:7]))
        self.verifier()
        self.report()

    def put(self, path, text):
        with open(path, "w", encoding="utf-8") as f:
            f.write(text)

    def verifier(self, status="PASS", rows=ROWS, head=None, name="v1-verifier.md"):
        text = "STATUS: %s\nRanges: api %s..%s\n%s## Full checks\napi: `make test` -> pass\n## Notes\n" % (
            status, self.base[:7], (head or self.head)[:7], ac_table(rows, self.LANG))
        self.put(os.path.join(self.topic, "work", name), text)

    def report(self, rows=ROWS, head=None, tree=None):
        h = HEADINGS[self.LANG]
        text = ("# %s 2: t\n\nscale: S\n\n| repo | branch | base | head | tree |\n| --- | --- | --- | --- | --- |\n"
                "| api | factory/t | %s | %s | %s |\n\n## %s\n\nBuilt.\n\n%s\n## Decision\n\ndecision: pending\n"
                % (h["title"], self.base[:7], (head or self.head)[:7], (tree or self.tree)[:12], h["summary"],
                   ac_table(rows, self.LANG)))
        self.put(os.path.join(self.topic, "attempts", "2.md"), text)

    def problems(self, gate, **kw):
        return check.problems(self.home, TOPIC, gate, **kw)

    def one(self, gate, *words):
        """The gate fails, and some line contains every word."""
        found = self.problems(gate)
        self.assertTrue(found, "gate %s holds but should not" % gate)
        self.assertTrue(any(all(w in line for w in words) for line in found), found)
        return found

    def cli(self, *args):
        out = subprocess.run([sys.executable, "-B", SCRIPT] + list(args), capture_output=True, text=True, timeout=30)
        return out.returncode, out.stdout.strip()


class Healthy(Home):
    def test_both_gates_hold(self):
        self.assertEqual(self.problems("verify"), [])
        self.assertEqual(self.problems("report"), [])

    def test_cli_prints_ok(self):
        self.assertEqual(self.cli(self.home, TOPIC, "verify"), (0, "ok"))
        self.assertEqual(self.cli(self.home, TOPIC, "report"), (0, "ok"))

    def test_cli_usage(self):
        self.assertEqual(self.cli(self.home, TOPIC)[0], 2)
        self.assertEqual(self.cli(self.home, TOPIC, "ship")[0], 2)
        self.assertEqual(self.cli(self.home, "nope", "verify")[0], 2)

    def test_cli_lists_problems(self):
        self.verifier(status="RUNNING")
        code, out = self.cli(self.home, TOPIC, "verify")
        self.assertEqual(code, 1)
        self.assertIn("RUNNING", out)

    def test_nothing_is_written(self):
        before = sorted(os.listdir(os.path.join(self.topic, "work")))
        self.problems("report")
        self.assertEqual(sorted(os.listdir(os.path.join(self.topic, "work"))), before)
        self.assertEqual(sh(self.repo, "git", "status", "--porcelain"), "")

    def test_unverified_with_reason_and_incomplete(self):
        rows = ROWS[:2] + [("R2-AC1", "api", "UNVERIFIED (not reached)", "ran out of turns")]
        self.verifier(status="INCOMPLETE", rows=rows)
        self.report(rows=rows)
        self.assertEqual(self.problems("report"), [])

    def test_fail_status_with_fail_row(self):
        rows = ROWS[:2] + [("R2-AC1", "api", "FAIL", "`curl /x` expected 200, got 500 at src/x.py:3")]
        self.verifier(status="FAIL", rows=rows)
        self.assertEqual(self.problems("verify"), [])

    def test_newest_verifier_file_is_used_unless_one_is_named(self):
        old = os.path.join(self.topic, "work", "v1-verifier.md")
        self.verifier(status="RUNNING", name="v2-verifier.md")
        os.utime(old, (1_700_000_000, 1_700_000_000))
        self.one("verify", "v2-verifier.md", "RUNNING")
        self.assertEqual(self.problems("verify", verifier_path=old), [])
        self.assertEqual(self.cli(self.home, TOPIC, "verify", "--verifier", old), (0, "ok"))


class VerifyGate(Home):
    def test_no_verifier_file(self):
        os.remove(os.path.join(self.topic, "work", "v1-verifier.md"))
        self.one("verify", "no verifier work file")

    def test_ac_missing_from_table(self):
        self.verifier(rows=[ROWS[0], ROWS[2]])
        found = self.one("verify", "R1-AC2", "no row")
        self.assertFalse(any("R1-AC1" in line for line in found), found)

    def test_ac_the_spec_lacks(self):
        self.verifier(rows=ROWS + [("R9-AC1", "api", "PASS", "x")])
        self.one("verify", "R9-AC1", "not an AC of spec.md")

    def test_ac_twice(self):
        self.verifier(rows=ROWS + [ROWS[0]])
        self.one("verify", "R1-AC1", "2 rows")

    def test_verdict_not_one_of_three(self):
        self.verifier(status="INCOMPLETE", rows=ROWS[:2] + [("R2-AC1", "api", "mostly PASS", "x")])
        self.one("verify", "R2-AC1", "verdict")

    def test_stale_head_in_ranges(self):
        self.verifier(head=self.base)
        self.one("verify", "Ranges head for api", self.head[:12])

    def test_head_moved_after_the_verdict(self):
        self.put(os.path.join(self.repo, "a.txt"), "three\n")
        sh(self.repo, "git", "add", "-A")
        commit(self.repo, "late fix")
        self.one("verify", "Ranges head for api")

    def test_ranges_must_name_every_repo(self):
        path = os.path.join(self.topic, "work", "v1-verifier.md")
        with open(path, encoding="utf-8") as f:
            text = f.read()
        self.put(path, text.replace("Ranges: api ", "Ranges: web "))
        self.one("verify", "Ranges does not name repository api")

    def test_symbolic_head_is_not_accepted(self):
        path = os.path.join(self.topic, "work", "v1-verifier.md")
        with open(path, encoding="utf-8") as f:
            text = f.read()
        self.put(path, text.replace(".." + self.head[:7], "..HEAD"))
        self.one("verify", "Ranges head for api is HEAD")

    def test_status_pass_with_non_pass_row(self):
        self.verifier(rows=ROWS[:2] + [("R2-AC1", "api", "UNVERIFIED", "no browser")])
        self.one("verify", "STATUS is PASS but R2-AC1 is UNVERIFIED")

    def test_fail_row_requires_status_fail(self):
        self.verifier(status="INCOMPLETE", rows=ROWS[:2] + [("R2-AC1", "api", "FAIL", "x")])
        self.one("verify", "R2-AC1 is FAIL")

    def test_status_running(self):
        self.verifier(status="RUNNING", rows=[(r[0], r[1], "UNVERIFIED (not reached)", "") for r in ROWS])
        self.one("verify", "STATUS is RUNNING")

    def test_status_missing_or_unfilled(self):
        self.verifier(status="PASS | FAIL | INCOMPLETE")
        self.one("verify", "STATUS is")
        path = os.path.join(self.topic, "work", "v1-verifier.md")
        with open(path, encoding="utf-8") as f:
            text = f.read()
        self.put(path, text.split("\n", 1)[1])
        self.one("verify", "no STATUS: line")

    def test_garbage_does_not_raise(self):
        for name in ("spec.md", "STATE.md", os.path.join("work", "v1-verifier.md"), os.path.join("attempts", "2.md")):
            path = os.path.join(self.topic, name)
            with open(path, "rb") as f:
                keep = f.read()
            with open(path, "wb") as f:
                f.write(b"|||\n| AC |\n\xff\xfe STATUS\nRanges:\n| repo | branch |\n|")
            self.assertTrue(self.problems("report"), name)
            with open(path, "wb") as f:
                f.write(keep)
        self.assertEqual(self.problems("report"), [])

    def test_repository_that_is_not_one(self):
        self.put(os.path.join(self.home, ".the-factory", "PROJECT.md"), PROJECT[self.LANG].replace("| api | api |", "| api | gone |"))
        self.one("verify", "repository api")


class ReportGate(Home):
    def test_report_missing(self):
        os.remove(os.path.join(self.topic, "attempts", "2.md"))
        self.one("report", "attempts/2.md", "missing")
        self.assertEqual(self.problems("verify"), [])

    def test_verdict_changed_in_report(self):
        rows = ROWS[:2] + [("R2-AC1", "api", "UNVERIFIED", "no browser")]
        self.verifier(status="INCOMPLETE", rows=rows)
        self.report(rows=ROWS)
        found = self.one("report", "R2-AC1 verdict differs")
        self.assertFalse(any("R1-AC1" in line for line in found), found)

    def test_evidence_changed_in_report(self):
        self.report(rows=[ROWS[0], (ROWS[1][0], "api", "PASS", "lint is clean"), ROWS[2]])
        self.one("report", "R1-AC2 evidence differs")

    def test_whitespace_differences_are_ignored(self):
        self.report(rows=[(a, r, v, "  " + e.replace(" ", "   ")) for a, r, v, e in ROWS])
        self.assertEqual(self.problems("report"), [])

    def test_row_dropped_from_report(self):
        self.report(rows=ROWS[:2])
        self.one("report", "R2-AC1", "no row in the report")

    def test_tree_changed_after_report(self):
        self.report(tree="0" * 40)
        self.one("report", "tree of api")

    def test_code_changed_after_report(self):
        self.put(os.path.join(self.repo, "a.txt"), "three\n")
        sh(self.repo, "git", "add", "-A")
        commit(self.repo, "late fix")
        found = self.problems("report")
        self.assertTrue(any("tree of api" in line for line in found), found)
        self.assertTrue(any("head of api" in line for line in found), found)

    def test_header_row_missing(self):
        path = os.path.join(self.topic, "attempts", "2.md")
        with open(path, encoding="utf-8") as f:
            text = f.read()
        self.put(path, text.replace("| api | factory/t |", "| web | factory/t |"))
        self.one("report", "no row for repository api")

    def test_report_fails_when_verify_fails(self):
        self.verifier(status="RUNNING")
        self.one("report", "STATUS is RUNNING")


class KoreanHealthy(Healthy):
    LANG = "ko"


class KoreanVerifyGate(VerifyGate):
    LANG = "ko"


class KoreanReportGate(ReportGate):
    LANG = "ko"


class UiGate(Home):
    """The ui-reviewer's work file: ten checks, one verdict each, a finding behind every FAIL."""

    CHECKS = ("errors", "overflow", "states", "keyboard", "contrast", "targets", "clipping", "names", "tokens", "mock")

    def ui(self, status="PASS", verdicts=None, findings="", head=None, evidence="2 pages at 390 and 1440", drop=()):
        verdicts = verdicts or {}
        rows = ["| U%d %s | %s | %s |" % (i, n, verdicts.get(i, "PASS"), evidence)
                for i, n in enumerate(self.CHECKS, 1) if i not in drop]
        text = "STATUS: %s\nRanges: api %s..%s\nShots: work/ui\n## Checks\n| check | verdict | evidence |\n%s\n## Findings\n%s## Looks\nnone\n" % (
            status, self.base[:7], (head or self.head)[:7], "\n".join(rows), findings)
        self.put(os.path.join(self.topic, "work", "u1-ui-reviewer.md"), text)
        return rows

    def test_no_ui_reviewer_file(self):
        self.one("ui", "no ui-reviewer work file")

    def test_a_finished_file_with_ten_verdicts_holds(self):
        self.ui(verdicts={6: "N/A", 9: "N/A", 10: "N/A"})
        self.assertEqual(self.problems("ui"), [])
        self.assertEqual(self.cli(self.home, TOPIC, "ui"), (0, "ok"))

    def test_a_check_left_out(self):
        self.ui(drop=(3,))
        self.one("ui", "U3 has 0 rows")

    def test_fail_needs_a_finding_and_status_fail(self):
        self.ui(status="FAIL", verdicts={2: "FAIL"})
        self.one("ui", "U2 is FAIL but no")
        self.ui(status="PASS", verdicts={2: "FAIL"}, findings="### F1 U2 api / @390\nSaw: scrolls sideways\n")
        self.one("ui", "STATUS is PASS but U2 is FAIL")
        self.ui(status="FAIL", verdicts={2: "FAIL"}, findings="### F1 U2 api / @390\nSaw: scrolls sideways\n")
        self.assertEqual(self.problems("ui"), [])

    def test_unverified_means_incomplete(self):
        self.ui(status="PASS", verdicts={3: "UNVERIFIED"})
        self.one("ui", "STATUS is PASS but U3 is UNVERIFIED")
        self.ui(status="INCOMPLETE", verdicts={3: "UNVERIFIED"})
        self.assertEqual(self.problems("ui"), [])
        self.ui(status="INCOMPLETE")
        self.one("ui", "no check is UNVERIFIED")

    def test_running_bad_verdict_and_empty_evidence(self):
        self.ui(status="RUNNING")
        self.one("ui", "STATUS is RUNNING")
        self.ui(verdicts={4: "looks fine"})
        self.one("ui", "U4 verdict is")
        self.ui(evidence="-")
        self.one("ui", "U1 is PASS with no evidence")

    def test_a_verdict_for_another_commit(self):
        self.ui(head="0" * 40)
        self.one("ui", "Ranges head for api")

    def test_the_report_must_carry_the_checks_table_unchanged(self):
        rows = self.ui(verdicts={9: "N/A"})
        self.one("report", "has no `| check | verdict | evidence |` table")
        path = os.path.join(self.topic, "attempts", "2.md")
        with open(path, encoding="utf-8") as f:
            report = f.read()
        table = "## UI review\n\n| check | verdict | %s |\n| --- | --- | --- |\n%s\n\n" % (HEADINGS[self.LANG]["evidence"], "\n".join(rows))
        self.put(path, report.replace("## Decision", table + "## Decision"))
        self.assertEqual(self.problems("report"), [])
        self.put(path, report.replace("## Decision", table.replace("| U9 tokens | N/A |", "| U9 tokens | PASS |") + "## Decision"))
        self.one("report", "U9 differs")

    def approve_mock(self, files=("S1.html",)):
        path = os.path.join(self.topic, "spec.md")
        with open(path, encoding="utf-8") as f:
            spec = f.read()
        self.put(path, spec + "\n## Screens\n\nMock: mock/ (variant A, approved 2026-12-27)\n")
        os.makedirs(os.path.join(self.topic, "mock"), exist_ok=True)
        for name in files:
            self.put(os.path.join(self.topic, "mock", name), "<p>mock</p>\n")

    def test_an_approved_mock_must_be_compared(self):
        self.approve_mock()
        self.ui(verdicts={10: "N/A"})
        self.one("ui", "U10 is N/A but spec.md names an approved mock")
        self.ui()
        self.assertEqual(self.problems("ui"), [])

    def test_mock_none_or_no_line_leaves_u10_free(self):
        self.ui(verdicts={10: "N/A"})
        self.assertEqual(self.problems("ui"), [])
        path = os.path.join(self.topic, "spec.md")
        with open(path, encoding="utf-8") as f:
            spec = f.read()
        self.put(path, spec + "\n## Screens\n\nMock: none (scale S)\n")
        self.assertEqual(self.problems("ui"), [])

    def test_without_a_ui_reviewer_file_the_report_gate_asks_for_no_table(self):
        self.assertEqual(self.problems("report"), [])


class KoreanUiGate(UiGate):
    LANG = "ko"


class TopicBranch(Home):
    """The topic's code is the branch named in STATE.md, not whatever the registered path has checked out."""

    def test_branch_checked_out_in_another_worktree(self):
        sh(self.repo, "git", "switch", "-q", "main")  # the registered path now holds another branch
        wt = os.path.join(self.home, "api-wt")
        sh(self.repo, "git", "worktree", "add", "-q", wt, "factory/t")
        self.assertEqual(self.problems("report"), [])

    def test_commit_in_the_worktree_is_seen(self):
        sh(self.repo, "git", "switch", "-q", "main")
        wt = os.path.join(self.home, "api-wt")
        sh(self.repo, "git", "worktree", "add", "-q", wt, "factory/t")
        self.put(os.path.join(wt, "a.txt"), "three\n")
        sh(wt, "git", "add", "-A")
        commit(wt, "later")
        self.one("verify", "Ranges head for api", "factory/t is at")
        self.one("report", "tree of api", "the tree of factory/t")

    def test_commit_on_the_other_branch_does_not_matter(self):
        sh(self.repo, "git", "switch", "-q", "main")
        self.put(os.path.join(self.repo, "b.txt"), "other\n")
        sh(self.repo, "git", "add", "-A")
        commit(self.repo, "unrelated")
        self.assertEqual(self.problems("report"), [])

    def test_missing_branch_is_named(self):
        sh(self.repo, "git", "switch", "-q", "main")
        sh(self.repo, "git", "branch", "-q", "-D", "factory/t")
        self.one("verify", "repository api", "has no branch factory/t")

    def test_empty_branch_cell_falls_back_to_head(self):
        path = os.path.join(self.topic, "STATE.md")
        with open(path, encoding="utf-8") as f:
            text = f.read()
        self.put(path, text.replace("| api | factory/t |", "| api | - |"))
        self.assertEqual(self.problems("report"), [])
        sh(self.repo, "git", "switch", "-q", "main")
        self.one("verify", "Ranges head for api", "HEAD is at")


TASKS_HEAD = ("## Tasks\n\n| id | repo | reqs | agent | model/effort | owns | after | parallel | status | merged | work |\n"
              "| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |\n")


class Planned(Home):
    """Helpers that rewrite STATE.md's Tasks table."""

    def tasks(self, *rows):
        path = os.path.join(self.topic, "STATE.md")
        with open(path, encoding="utf-8") as f:
            text = f.read()
        self.put(path, text[:text.index("## Tasks")] + TASKS_HEAD + "".join("| %s |\n" % " | ".join(r) for r in rows))

    @staticmethod
    def row(tid, reqs, owns, after="-", parallel="no", status="waiting", repo="api", agent="implementer"):
        return (tid, repo, reqs, agent, "sonnet/high", owns, after, parallel, status, "-", "-")


class PlanGate(Planned):
    def test_a_named_mock_must_be_in_the_topic_folder(self):
        self.tasks(self.row("T1", "R1, R2", "src/**"))
        path = os.path.join(self.topic, "spec.md")
        with open(path, encoding="utf-8") as f:
            spec = f.read()
        self.put(path, spec + "\nMock: mock/ (variant B, approved 2026-12-27)\n")
        self.one("plan", "Mock: names mock/", "no HTML file")
        os.makedirs(os.path.join(self.topic, "mock"))
        self.put(os.path.join(self.topic, "mock", "S1.html"), "<p>mock</p>\n")
        self.assertEqual(self.problems("plan"), [])
        self.put(path, spec + "\nMock: ../other/mock/\n")
        self.one("plan", "Mock: names ../other/mock/")
        self.put(path, spec + "\nMock: none (the human said no mock)\n")
        self.assertEqual(self.problems("plan"), [])

    def test_requirement_id_covers_its_acs(self):
        self.tasks(self.row("T1", "R1, R2", "src/**"))
        self.assertEqual(self.problems("plan"), [])

    def test_ac_ids_cover_too(self):
        self.tasks(self.row("T1", "R1-AC1, R1-AC2", "src/**"), self.row("T2", "R2-AC1", "docs/**", after="T1"))
        self.assertEqual(self.problems("plan"), [])

    def test_uncovered_ac(self):
        self.tasks(self.row("T1", "R1", "src/**"))
        self.one("plan", "R2-AC1", "no task covers it")

    def test_retired_task_covers_nothing(self):
        self.tasks(self.row("T1", "R1", "src/**"), self.row("T2", "R2", "docs/**", status="retired"))
        self.one("plan", "R2-AC1", "no task covers it")

    def test_done_task_moved_to_the_log_still_covers(self):
        make_old(os.path.join(self.topic, "STATE.md"))  # LOG.md rows are the old format's
        self.tasks(self.row("T2", "R2", "docs/**", status="todo"))
        self.put(os.path.join(self.topic, "LOG.md"),
                 "- 10:00 T1 done, merged\n| %s |\n" % " | ".join(self.row("T1", "R1", "src/**", status="done")))
        self.assertEqual(self.problems("plan"), [])

    def test_every_state_but_retired_is_live(self):
        states = ("waiting", "ready", "running", "needs-human", "problem", "failed", "done")
        for status in states:
            with self.subTest(status=status):
                self.tasks(self.row("T1", "R1", "src/**", status=status), self.row("T2", "R2", "docs/**", status=status))
                self.assertEqual(self.problems("plan"), [])
                self.assertEqual(self.cli(self.home, TOPIC, "plan"), (0, "ok"))
        self.tasks(self.row("T1", "R1", "src/**", status="retired"), self.row("T2", "R2", "docs/**", status="retired"))
        self.one("plan", "the Tasks table has no task")

    def test_the_new_format_does_not_read_the_log(self):
        self.tasks(self.row("T2", "R2", "docs/**"))
        self.put(os.path.join(self.topic, "LOG.md"), "| %s |\n" % " | ".join(self.row("T1", "R1", "src/**", status="done")))
        self.one("plan", "R1-AC1", "no task covers it")

    def test_process_cards_in_the_events_file_change_nothing(self):
        events = os.path.join(self.topic, "events.jsonl")
        created = ('{"time":"2027-01-02T03:04:05.678Z","event":"created","card":"P1","kind":"process",'
                   '"from":"-","to":"ready","actor":"main","role":"planner","title":"plan","reqs":["R2"],'
                   '"owns":"","after":[],"parallel":"no","model":"opus/high","repo":""}\n')
        for rows in ([self.row("T1", "R1, R2", "src/**")], [self.row("T1", "R1", "src/**")]):
            self.tasks(*rows)
            without = self.problems("plan")
            self.put(events, created)
            self.assertEqual(self.problems("plan"), without)
            os.remove(events)

    def test_unknown_requirement(self):
        self.tasks(self.row("T1", "R1, R2, R9", "src/**"))
        self.one("plan", "task T1", "R9")

    def test_unknown_repository_and_no_owner(self):
        self.tasks(self.row("T1", "R1, R2", "-", repo="web"))
        self.one("plan", "task T1", "repository web is not in PROJECT.md")
        self.one("plan", "task T1", "owns no files")

    def test_after_must_name_a_task(self):
        self.tasks(self.row("T1", "R1, R2", "src/**", after="T7"))
        self.one("plan", "task T1", "comes after T7")

    def test_parallel_tasks_on_the_same_ground(self):
        self.tasks(self.row("T1", "R1", "src/**, tests/a/**", parallel="yes"),
                   self.row("T2", "R2", "src/pay/retry.py", parallel="yes"))
        self.one("plan", "tasks T1 and T2", "src/**", "src/pay/retry.py")

    def test_parallel_tasks_on_separate_ground(self):
        self.tasks(self.row("T1", "R1", "src/a/**, tests/*.py", parallel="yes"),
                   self.row("T2", "R2", "src/ab/**, tests/*.md", parallel="yes"))
        self.assertEqual(self.problems("plan"), [])

    def test_sequential_tasks_may_share_files(self):
        self.tasks(self.row("T1", "R1", "src/**"), self.row("T2", "R2", "src/**", after="T1"))
        self.assertEqual(self.problems("plan"), [])

    def test_needs_no_repository_rows_yet(self):
        path = os.path.join(self.topic, "STATE.md")
        with open(path, encoding="utf-8") as f:
            text = f.read()
        self.put(path, text.replace("| api | factory/t | %s | - |\n" % self.base[:7], ""))
        self.tasks(self.row("T1", "R1, R2", "src/**"))
        self.assertEqual(self.problems("plan"), [])

    def test_tests_first(self):
        self.tasks(self.row("T1", "R1", "tests/accept/**", agent="test-writer"),
                   self.row("T2", "R1, R2", "src/**, tests/unit/**", after="T1"))
        self.assertEqual(self.problems("plan"), [])

    def test_tests_first_through_a_chain(self):
        self.tasks(self.row("T1", "R1-AC1", "tests/accept/**", agent="test-writer"),
                   self.row("T2", "R2", "docs/**", after="T1"),
                   self.row("T3", "R1", "src/**", after="T2"))
        self.assertEqual(self.problems("plan"), [])

    def test_implementer_alongside_its_test_writer(self):
        self.tasks(self.row("T1", "R1-AC1", "tests/accept/**", agent="test-writer", parallel="yes"),
                   self.row("T2", "R1, R2", "src/**", parallel="yes"))
        self.one("plan", "tasks T1 and T2", "R1-AC1", "must come after it")

    def test_implementer_before_its_test_writer(self):
        self.tasks(self.row("T1", "R1, R2", "src/**"),
                   self.row("T2", "R1", "tests/accept/**", agent="test-writer", after="T1"))
        self.one("plan", "tasks T2 and T1", "must come after it")

    def test_implementer_owns_the_acceptance_tests(self):
        self.tasks(self.row("T1", "R1", "tests/**", agent="test-writer"),
                   self.row("T2", "R1, R2", "src/**, tests/unit/**", after="T1"))
        self.one("plan", "tasks T1 and T2", "may own test-writer T1's tests", "tests/unit/**")

    def test_tests_first_only_where_they_meet(self):
        # T1 is done before a later test fix (T3); T2 tests R2, which only T4 builds, in another repository.
        self.put(os.path.join(self.home, ".the-factory", "PROJECT.md"),
                 PROJECT[self.LANG].replace("| api | api |", "| web | web | main | - | - | - | - | - |\n| api | api |", 1))
        self.tasks(self.row("T1", "R1", "src/**, tests/unit/**", status="done"),
                   self.row("T2", "R2", "tests/**", agent="test-writer"),
                   self.row("T3", "R1", "tests/accept/**", agent="test-writer", after="T1"),
                   self.row("T4", "R2", "web/**", repo="web"))
        out = self.problems("plan")
        self.assertEqual(out, [], out)

    def test_cli(self):
        self.tasks(self.row("T1", "R1", "src/**"))
        code, out = self.cli(self.home, TOPIC, "plan")
        self.assertEqual(code, 1)
        self.assertIn("R2-AC1", out)


class TaskGate(Planned):
    """T1 owns a.txt and src/**; the fixture's one commit on factory/t changed a.txt after `base`."""

    def setUp(self):
        super().setUp()
        self.tasks(self.row("T1", "R1, R2", "a.txt, src/**"))
        self.work()

    def work(self, status="DONE", extra=""):
        self.put(os.path.join(self.topic, "work", "T1-implementer.md"),
                 "STATUS: %s\nBranch: factory/t    Commits: %s\n## Per AC\nR1-AC1: done\n%s" % (status, self.head[:7], extra))

    def gate(self, **kw):
        return self.problems("task", task="T1", since=kw.pop("since", self.base), **kw)

    def add(self, where, name, text="x\n", message="more"):
        os.makedirs(os.path.dirname(os.path.join(where, name)), exist_ok=True)
        self.put(os.path.join(where, name), text)
        sh(where, "git", "add", "-A")
        commit(where, message)

    def test_holds(self):
        self.assertEqual(self.gate(), [])

    def test_not_done(self):
        self.work(status="PARTIAL")
        self.assertTrue(any("STATUS is PARTIAL" in p for p in self.gate()))

    def test_missing_work_file(self):
        os.remove(os.path.join(self.topic, "work", "T1-implementer.md"))
        self.assertTrue(any("work file is missing" in p for p in self.gate()))

    def test_no_commit_since(self):
        self.assertTrue(any("no commit on factory/t" in p for p in self.gate(since=self.head)))

    def test_file_outside_owns(self):
        self.add(self.repo, "lib/other.py")
        found = self.gate()
        self.assertTrue(any("changed lib/other.py, which it does not own" in p for p in found), found)

    def test_file_under_an_owned_folder(self):
        self.add(self.repo, "src/deep/x.py")
        self.assertEqual(self.gate(), [])

    def test_owned_file_left_uncommitted(self):
        os.makedirs(os.path.join(self.repo, "src"))
        self.put(os.path.join(self.repo, "src", "new.py"), "x\n")
        self.put(os.path.join(self.repo, "notes.tmp"), "x\n")  # not owned: not this task's business
        found = self.gate()
        self.assertEqual([p for p in found if "uncommitted" in p], ["task T1: left src/new.py uncommitted"])

    def test_task_branch_in_a_worktree(self):
        sh(self.repo, "git", "switch", "-q", "main")
        wt = os.path.join(self.topic, "wt", "T1")
        sh(self.repo, "git", "worktree", "add", "-q", wt, "-b", "factory/t--T1", "factory/t")
        self.add(wt, "src/a.py")
        self.assertEqual(self.gate(since=self.head), [])
        self.add(wt, "README.md")
        found = self.gate(since=self.head)
        self.assertTrue(any("changed README.md" in p for p in found), found)

    def test_since_must_be_on_the_branch(self):
        self.assertTrue(any("--since" in p for p in self.gate(since="0123456789abcdef")))
        self.assertTrue(any("--since" in p for p in self.gate(since="HEAD")))

    def test_fix_needs_a_root_cause(self):
        self.assertTrue(any("no root cause" in p for p in self.gate(fix=True)))
        self.work(extra="## Root cause\n<fix tasks only: path:line — cause>\n## Commands run\n")
        self.assertTrue(any("no root cause" in p for p in self.gate(fix=True)))
        self.work(extra="## Root cause\nsrc/a.py:12 — off by one in the retry count; red before, green after\n## Commands run\n")
        self.assertEqual(self.gate(fix=True), [])

    def test_unknown_task(self):
        self.assertTrue(any("has no row" in p for p in self.problems("task", task="T9", since=self.base)))

    def test_cli(self):
        self.assertEqual(self.cli(self.home, TOPIC, "task", "T1", "--since", self.base), (0, "ok"))
        self.assertEqual(self.cli(self.home, TOPIC, "task", "T1")[0], 2)
        self.assertEqual(self.cli(self.home, TOPIC, "verify", "--since", self.base)[0], 2)


class Evidence(Home):
    def test_pass_without_evidence(self):
        self.verifier(rows=[ROWS[0], ("R1-AC2", "api", "PASS", ""), ROWS[2]])
        self.one("verify", "R1-AC2 is PASS with no evidence")

    def test_fail_without_evidence(self):
        self.verifier(status="FAIL", rows=[ROWS[0], ("R1-AC2", "api", "FAIL", "-"), ROWS[2]])
        self.one("verify", "R1-AC2 is FAIL with no evidence")

    def test_unverified_needs_none(self):
        self.verifier(status="INCOMPLETE", rows=[ROWS[0], ROWS[1], ("R2-AC1", "api", "UNVERIFIED (not reached)", "")])
        self.assertEqual(self.problems("verify"), [])


class Patterns(unittest.TestCase):
    def test_owned(self):
        for path, patterns, want in [
            ("src/a/b.py", ["src/**"], True), ("src/a/b.py", ["src/*"], False), ("src/b.py", ["src/*.py"], True),
            ("src/a/b.py", ["src/a/"], True), ("src/a/b.py", ["src/a"], True), ("src/ab/c.py", ["src/a"], False),
            ("tests/x/test_a.py", ["**/test_*.py"], True), ("test_a.py", ["**/test_*.py"], True),
            ("a.txt", ["./a.txt"], True), ("b.txt", ["a.txt", "c.txt"], False), ("a.txt", [], False),
        ]:
            self.assertEqual(check.owned(path, patterns), want, (path, patterns))

    def test_may_overlap(self):
        for a, b, want in [
            ("src/**", "src/a.py", True), ("src/a/**", "src/ab/**", False), ("src/*.py", "src/*.md", False),
            ("src/a.py", "src/a.py", True), ("src/a.py", "src/b.py", False), ("src", "src/a.py", True),
            ("src/**", "tests/**", False), ("**/*.py", "src/**", True), ("src/a", "src/a/**", True),
        ]:
            self.assertEqual(check.may_overlap(a, b), want, (a, b))
            self.assertEqual(check.may_overlap(b, a), want, (b, a))


class Formats(Home):
    """STATE.md's `format:` line: none is the old format, 2 is this one, anything else is newer than this plugin."""

    GATE_ARGS = (["plan"], ["task", "T1", "--since", "0000000"], ["verify"], ["report"], ["ui"])

    def snapshot(self):
        found = {}
        for folder, _dirs, files in os.walk(self.topic):
            for name in files:
                path = os.path.join(folder, name)
                with open(path, "rb") as f:
                    found[path] = (f.read(), os.stat(path).st_mtime_ns)
        return found

    def refused(self, *words):
        before = self.snapshot()
        for args in self.GATE_ARGS:
            with self.subTest(gate=args[0]):
                code, out = self.cli(self.home, TOPIC, *args)
                self.assertEqual(code, 1, out)
                self.assertEqual(len(out.splitlines()), 1, out)
                for word in words:
                    self.assertIn(word, out)
        self.assertEqual(self.snapshot(), before)

    def test_an_unknown_format_is_refused(self):
        path = os.path.join(self.topic, "STATE.md")
        with open(path, encoding="utf-8") as f:
            text = f.read()
        for value in ("7", "1", ""):
            with self.subTest(format=value):
                self.put(path, text.replace("format: 2", "format: " + value))
                self.refused("이 플러그인 버전이 모르는 형식")
                found = self.problems("report")
                self.assertEqual(len(found), 1, found)
                self.assertIn("이 플러그인 버전이 모르는 형식", found[0])

    def test_the_old_format_points_to_migrate(self):
        make_old(os.path.join(self.topic, "STATE.md"))
        self.refused("migrate", TOPIC)

    def test_the_function_still_reads_the_old_format(self):
        make_old(os.path.join(self.topic, "STATE.md"))
        self.assertEqual(self.problems("verify"), [])
        self.assertEqual(self.problems("report"), [])
        self.verifier(status="RUNNING")
        self.one("report", "STATUS is RUNNING")

    def test_a_format_line_in_a_comment_does_not_count(self):
        path = os.path.join(self.topic, "STATE.md")
        with open(path, encoding="utf-8") as f:
            text = f.read()
        self.put(path, text + "\n<!--\nformat: 7\n-->\n")
        self.assertEqual(self.cli(self.home, TOPIC, "verify"), (0, "ok"))


del Home, Planned  # base classes, not test cases


class Templates(unittest.TestCase):
    """The parsers read the shipped templates of both languages."""

    def template(self, *parts):
        with open(os.path.join(HERE, "..", "templates", *parts), encoding="utf-8") as f:
            return f.read()

    def test_spec_templates(self):
        for lang in ("en", "ko"):
            self.assertEqual(check.spec_acs(self.template(lang, "spec.md")), ["R1-AC1"], lang)
            self.assertIsNone(check.spec_mock(self.template(lang, "spec.md")), lang)

    def test_attempt_and_project_templates(self):
        for lang in ("en", "ko"):
            attempt = check.strip_comments(self.template(lang, "attempt.md"))
            self.assertEqual(check.ac_rows(attempt), [], lang)
            self.assertEqual(check.ui_rows(attempt), [], lang)
            ui = check.table(self.template(lang, "PROJECT.md"), ("repo", "ui-paths"))
            self.assertEqual(ui, [], lang)
            self.assertEqual(check.table(attempt, ("repo", "branch", "base", "head", "tree")), [], lang)
            slots = [r[0] for r in check.table(self.template(lang, "PROJECT.md"), ("slot",))]
            self.assertEqual(slots, ["interview", "simplify", "design", "prose", "pr-body"], lang)
            project = check.table(self.template(lang, "PROJECT.md"), ("repo", "path"))
            self.assertEqual(len(project), 1, lang)

    def test_state_template(self):
        self.assertEqual(check.table(self.template("STATE.md"), ("repo", "branch")), [])
        self.assertEqual(check.kv(self.template("STATE.md"), "attempt"), "1")


if __name__ == "__main__":
    unittest.main()
