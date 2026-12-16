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


del Home  # a base class, not a test case


class Templates(unittest.TestCase):
    """The parsers read the shipped templates of both languages."""

    def template(self, *parts):
        with open(os.path.join(HERE, "..", "templates", *parts), encoding="utf-8") as f:
            return f.read()

    def test_spec_templates(self):
        for lang in ("en", "ko"):
            self.assertEqual(check.spec_acs(self.template(lang, "spec.md")), ["R1-AC1"], lang)

    def test_attempt_and_project_templates(self):
        for lang in ("en", "ko"):
            attempt = check.strip_comments(self.template(lang, "attempt.md"))
            self.assertEqual(check.ac_rows(attempt), [], lang)
            self.assertEqual(check.table(attempt, ("repo", "branch", "base", "head", "tree")), [], lang)
            project = check.table(self.template(lang, "PROJECT.md"), ("repo", "path"))
            self.assertEqual(len(project), 1, lang)

    def test_state_template(self):
        self.assertEqual(check.table(self.template("STATE.md"), ("repo", "branch")), [])
        self.assertEqual(check.kv(self.template("STATE.md"), "attempt"), "1")


if __name__ == "__main__":
    unittest.main()
