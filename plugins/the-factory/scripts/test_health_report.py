"""Acceptance tests: the formats and filters of `report`, that it leaves the records alone, and what it says
without a finished check (R7-AC3, R9-AC1..AC5, R9-AC7..AC12).

    python3 -m unittest discover -s scripts -p 'test_health_report.py' -v
"""
import hashlib
import html.parser
import importlib
import json
import os
import re
import unittest
from unittest import mock

import health_fixture

health_fixture.guard()

# Findings by the area (bundle of the default repository) whose review reports them.
LIB = {"title": "TITLE-lib-value-is-dropped", "evidence": "EVIDENCE-lib-cited-line", "severity": "high"}
APP = {"title": "TITLE-app-output-is-wrong", "evidence": "EVIDENCE-app-cited-line", "severity": "low"}


class Page(html.parser.HTMLParser):
    """What a reader of report.html sees: headings and list items in document order, and the finding elements."""

    def __init__(self, document):
        super().__init__()
        self.blocks = []  # [tag, text] of every h1..h6 and li, in document order
        self.findings = []  # attributes of every element with data-status and data-level
        self._open = []
        self.feed(document)
        self.close()

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if "data-status" in attrs and "data-level" in attrs:
            self.findings.append(attrs)
        if re.fullmatch("h[1-6]|li", tag):
            block = [tag, ""]
            self.blocks.append(block)
            self._open.append(block)

    def handle_endtag(self, tag):
        if self._open and self._open[-1][0] == tag:
            self._open.pop()

    def handle_data(self, data):
        for block in self._open:
            block[1] += data


class ReportCase(health_fixture.HealthCase):
    def setUp(self):
        super().setUp()
        self.repo = self.make_repo("alpha-svc")
        self.R = self.records("alpha-svc")

    # -- a finished check ---------------------------------------------------------------------------------------

    def check(self, findings=None, tools=()):
        """One whole check. findings: {area: [fields]}; tools: what the (replaced) tool runner returns."""
        findings = findings or {}
        checks = importlib.import_module("checks")

        def answer(shown):
            if shown["mode"] != "review":
                return {}
            return {"issues": findings.get(shown["area"], [])}

        with mock.patch.object(checks, "collect", return_value=list(tools)):
            done = self.complete(self.repo, answer=answer)
        self.assertEqual(done["status"], "complete")
        return done

    def ids(self, done):
        """{title: id} of the confirmed findings of the run `done`."""
        run = self.read_json(self.R, "runs", done["run"] + ".json")
        return {i["title"]: i["id"] for i in run["issues"]}

    # -- report and the files -----------------------------------------------------------------------------------

    def report(self, *args):
        """`HK report args...`, which must succeed. Returns its stdout."""
        result = self.main("report", *args, repo=self.repo)
        self.assertEqual(result.code, 0, "report %s\nstdout: %s\nstderr: %s" % (args, result.out, result.err))
        return result.out

    def text(self, name):
        with open(os.path.join(self.R, name), encoding="utf-8") as stream:
            return stream.read()

    def digest(self, name):
        with open(os.path.join(self.R, name), "rb") as stream:
            return hashlib.sha256(stream.read()).hexdigest()

    def exists(self, name):
        return os.path.exists(os.path.join(self.R, name))

    def digests(self, names):
        return {name: self.digest(name) for name in names if self.exists(name)}

    def chrome(self):
        """Replace the browser and the PDF printer. Returns the list of (document, target) that pdf() received."""
        render = importlib.import_module("render")
        printed = []

        def fake(document, target):
            printed.append((document, os.fspath(target)))
            with open(target, "wb") as stream:
                stream.write(b"%%PDF-1.4 print %d\n%%%%EOF\n" % len(printed))

        for name, replacement in (("browser", lambda *a, **k: "/fake/chrome"), ("pdf", fake)):
            patch = mock.patch.object(render, name, replacement)
            patch.start()
            self.addCleanup(patch.stop)
        return printed


class ToolResults(ReportCase):
    def test_r7_ac3_tool_results_are_in_their_own_section_and_not_counted(self):
        failed = {"root": ".", "command": "ruff check .", "status": "failed", "detail": "exit 1\nE501 too long"}
        self.check(tools=[failed])
        info = json.loads(self.report("html"))
        self.assertEqual(sum(info["counts"].values()), 0, info["counts"])
        self.assertEqual(info["matched"], 0)
        page = Page(self.text("report.html"))
        self.assertEqual(page.findings, [], "the tool result is listed as a finding")
        headings = [n for n, (tag, text) in enumerate(page.blocks)
                    if tag != "li" and "미확인 사항과 도구 실행" in text]
        self.assertTrue(headings, "no heading 미확인 사항과 도구 실행: %r" % page.blocks)
        section = []
        for tag, text in page.blocks[headings[0] + 1:]:
            if tag != "li":
                break
            section.append(text)
        self.assertTrue([t for t in section if "ruff check ." in t and "failed" in t], section)


class Filters(ReportCase):
    def test_r9_ac1_a_finding_of_the_previous_check_that_is_gone_is_resolved(self):
        first = self.ids(self.check({"lib": [LIB], "app": [APP]}))
        self.put(self.repo, "lib/value.py", 'def read(): return "fixed"\n')
        self.commit(self.repo, "fix")
        fresh = dict(LIB, title="TITLE-lib-new-cause", rule="new-cause")
        second = self.ids(self.check({"lib": [fresh]}))
        self.assertNotIn(LIB["title"], second, "the scenario needs the lib finding to be gone")
        out = self.report("cli", "--status", "resolved")
        self.assertIn(first[LIB["title"]], out)
        self.assertNotIn(first[APP["title"]], out, "a finding that is still there is not resolved")
        self.assertNotIn(second[fresh["title"]], out, "a new finding is not resolved")

    def test_r9_ac2_severity_keeps_only_that_level(self):
        critical = dict(LIB, title="TITLE-critical", severity="critical", rule="worst-cause")
        self.check({"lib": [critical, LIB], "app": [APP]})
        titles = {"critical": critical["title"], "high": LIB["title"], "low": APP["title"]}
        for level, wanted in titles.items():
            with self.subTest(level):
                out = self.report("cli", "--severity", level)
                self.assertEqual([t for t in titles.values() if t in out], [wanted], out)

    def test_r9_ac3_a_filtered_html_goes_to_selection_only(self):
        self.check({"lib": [LIB], "app": [APP]})
        self.report("html")
        before = self.digest("report.html")
        for filters in (["--severity", "high"], ["--status", "all"], ["--area", "lib"], ["--summary"]):
            with self.subTest(filters=filters):
                if self.exists("selection.html"):
                    os.remove(os.path.join(self.R, "selection.html"))
                info = json.loads(self.report("html", *filters))
                self.assertTrue(self.exists("selection.html"))
                self.assertEqual(info["path"], os.path.join(self.R, "selection.html"))
                self.assertEqual(self.digest("report.html"), before)
        self.report("html", "--severity", "high")
        shown = Page(self.text("selection.html")).findings
        self.assertEqual([f["data-level"] for f in shown], ["high"])

    def test_r9_ac8_area_keeps_only_areas_containing_the_text_whatever_the_case(self):
        self.check({"lib": [LIB], "app": [APP]})
        for area, kept, dropped in (("lib", LIB, APP), ("app", APP, LIB), ("LI", LIB, APP)):
            with self.subTest(area=area):
                out = self.report("cli", "--area", area)
                self.assertIn(kept["title"], out)
                self.assertNotIn(dropped["title"], out)

    def test_r9_ac9_summary_has_the_counts_and_no_single_finding(self):
        done = self.check({"lib": [LIB], "app": [APP]})
        ids = self.ids(done)
        coverage = json.loads(self.report("html"))["coverage"]
        cli = self.report("cli", "--summary")
        for count in ("긴급 0", "높음 1", "보통 0", "낮음 1"):
            self.assertRegex(cli, count + r"(?!\d)")
        self.assertIn(coverage, cli, "the summary says what was checked")
        self.report("markdown", "--summary")
        markdown = self.text("selection.md")
        for finding in (LIB, APP):
            for unwanted in (finding["evidence"], finding["title"], ids[finding["title"]]):
                self.assertNotIn(unwanted, cli)
                self.assertNotIn(unwanted, markdown)

    def test_r9_ac9_summary_html_drops_only_the_details(self):
        self.check({"lib": [LIB], "app": [APP]})
        self.report("html", "--summary")
        document = self.text("selection.html")
        for finding in (LIB, APP):
            self.assertIn(finding["title"], document)
            self.assertNotIn(finding["evidence"], document)


class Records(ReportCase):
    def test_r9_ac4_report_changes_neither_the_check_records_nor_the_ignore_list(self):
        done = self.check({"lib": [LIB], "app": [APP]})
        ignored = {"items": {self.ids(done)[APP["title"]]: "accepted risk"}}
        self.put(self.R, "ignored.json", json.dumps(ignored))
        self.chrome()
        kept = ["state.json", "ignored.json"] + ["runs/" + p for p in
                                                 health_fixture.tree(os.path.join(self.R, "runs"))
                                                 if not p.endswith("/")]
        before = self.digests(kept)
        self.assertIn("runs/%s.json" % done["run"], before)
        runs = health_fixture.tree(os.path.join(self.R, "runs"))
        outputs = [n for n in os.listdir(self.R) if n.startswith(("report.", "selection."))]
        files = self.digests(outputs)
        for filters in ([], ["--severity", "high"], ["--status", "all"], ["--summary"]):
            self.report("cli", *filters)
        self.assertEqual(sorted(n for n in os.listdir(self.R) if n.startswith(("report.", "selection."))),
                         sorted(outputs), "cli writes no file")
        self.assertEqual(self.digests(outputs), files, "cli writes no file")
        for fmt in ("html", "markdown", "pdf"):
            self.report(fmt)
            self.report(fmt, "--status", "ignored")
        self.assertEqual(self.digests(kept), before)
        self.assertEqual(health_fixture.tree(os.path.join(self.R, "runs")), runs)


class NoFinishedCheck(ReportCase):
    # A state.json of the old engine: it has no `snapshot` key (C6).
    OLD = json.dumps({"version": 1, "run": "20260101T000000Z-00000000", "status": "complete",
                      "latest": "20260101T000000Z-00000000", "records": {}})

    def old_records(self):
        for name, text in (("state.json", self.OLD), ("map.md", "# old map\n"), ("units/a.md", "old\n"),
                           ("lock", "")):
            self.put(self.R, name, text)

    def contents(self):
        return {p: None if p.endswith("/") else self.digest(p) for p in health_fixture.tree(self.R)}

    def refused(self, *command):
        result = self.hk(*command, repo=self.repo)
        self.assertEqual(result.code, 2, "%r\nstdout: %s\nstderr: %s" % (command, result.out, result.err))
        self.assertIn("/the-factory:health-check", result.err)

    def test_r9_ac5_without_records_report_points_to_health_check(self):
        for fmt in ([], ["cli"], ["markdown"], ["pdf"]):
            with self.subTest(fmt=fmt):
                self.refused("report", *fmt)
        for name in ("report.html", "report.md", "report.pdf"):
            self.assertFalse(self.exists(name), name)

    def test_r9_ac5_a_planned_but_unfinished_check_is_not_a_finished_one(self):
        self.ok(self.hk("plan", repo=self.repo))
        self.refused("report")
        self.assertFalse(self.exists("report.html"))

    def test_r9_ac5_with_only_old_records_report_points_to_health_check_and_deletes_nothing(self):
        self.old_records()
        before = self.contents()
        self.refused("report")
        after = self.contents()
        self.assertEqual(after["state.json"], before["state.json"])
        self.assertEqual({p: after.get(p, "deleted") for p in before}, before)

    def test_r9_ac5_ignore_and_restore_refuse_the_same_way(self):
        # R9: "(`ignore`·`restore`도 같다)"
        self.old_records()
        before = self.contents()
        for command in (["ignore", "HK-0000000000", "reason"], ["restore", "HK-0000000000"]):
            with self.subTest(command[0]):
                self.refused(*command)
                after = self.contents()
                self.assertEqual({p: after.get(p, "deleted") for p in before}, before)


class Pdf(ReportCase):
    def test_r9_ac7_without_a_browser_pdf_says_why_and_writes_nothing(self):
        self.check({"lib": [LIB]})
        render = importlib.import_module("render")
        with mock.patch.object(render, "browser", return_value=None):
            for filters, name in (([], "report.pdf"), (["--severity", "high"], "selection.pdf")):
                with self.subTest(name):
                    result = self.main("report", "pdf", *filters, repo=self.repo)
                    self.assertEqual(result.code, 2, result.out + result.err)
                    self.assertIn("Chrom", result.err)
                    self.assertFalse(self.exists(name))

    def test_r9_ac10_a_filtered_pdf_goes_to_selection_only(self):
        self.check({"lib": [LIB], "app": [APP]})
        printed = self.chrome()
        self.report("pdf")
        self.assertEqual(printed[-1][1], os.path.join(self.R, "report.pdf"))
        before = self.digest("report.pdf")
        self.report("pdf", "--severity", "high")
        document, target = printed[-1]
        self.assertEqual(target, os.path.join(self.R, "selection.pdf"))
        self.assertTrue(self.exists("selection.pdf"))
        self.assertEqual(self.digest("report.pdf"), before)
        self.assertIn(LIB["title"], document)
        self.assertNotIn(APP["title"], document)


class Markdown(ReportCase):
    def test_r9_ac11_markdown_writes_headings_and_a_table_row_per_finding(self):
        ids = self.ids(self.check({"lib": [LIB], "app": [APP]}))
        info = json.loads(self.report("markdown"))
        self.assertEqual(info["path"], os.path.join(self.R, "report.md"))
        self.assertEqual(info["matched"], 2)
        markdown = self.text("report.md")
        lines = markdown.splitlines()
        self.assertTrue(lines[0].startswith("# "), lines[0])
        rows = [line for line in lines if line.lstrip().startswith("|")]
        for finding, label in ((LIB, "높음"), (APP, "낮음")):
            key = ids[finding["title"]]
            self.assertTrue([r for r in rows if key in r and finding["title"] in r and label in r],
                            "no table row with %s, its title and %s:\n%s" % (key, label, markdown))
            self.assertIn(finding["evidence"], markdown, "the same content as cli")
        for path in ("lib/value.py", "app/entry.py"):
            self.assertIn(path, markdown, "the same content as cli")

    def test_r9_ac12_a_filtered_markdown_goes_to_selection_only(self):
        self.check({"lib": [LIB], "app": [APP]})
        self.report("markdown")
        before = self.digest("report.md")
        self.report("markdown", "--severity", "high")
        self.assertEqual(self.digest("report.md"), before)
        selection = self.text("selection.md")
        self.assertIn(LIB["title"], selection)
        self.assertNotIn(APP["title"], selection)


if __name__ == "__main__":
    unittest.main()
