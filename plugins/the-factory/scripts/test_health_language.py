"""Acceptance tests: messages, reports and reviewer input follow `language` of the home's PROJECT.md
(R13-AC1..AC5).

    python3 -m unittest discover -s scripts -p 'test_health_language.py' -v
"""
import importlib
import os
import re
import unittest
from unittest import mock

import health_fixture

health_fixture.guard()

HANGUL = re.compile("[\uac00-\ud7a3]")

FAILED_TOOL = {"root": ".", "command": "ruff check .", "status": "failed", "detail": "exit 1\nE501 too long"}


class LanguageCase(health_fixture.HealthCase):
    def setUp(self):
        super().setUp()
        self.repo = self.make_repo("alpha-svc")
        self.R = self.records("alpha-svc")

    def use(self, language):
        """Switch the home to `language`, with no records of the repository."""
        self.language = language
        self.write_profile()
        if os.path.isdir(self.R):
            self.forget("alpha-svc")

    def tools(self, *results):
        """Replace the tool runner."""
        return mock.patch.object(importlib.import_module("checks"), "collect", return_value=list(results))

    def check(self, findings, tools=()):
        """One whole check. findings: {area: [fields]}."""
        def answer(shown):
            if shown["mode"] != "review":
                return {}
            return {"issues": findings.get(shown["area"], [])}

        with self.tools(*tools):
            done = self.complete(self.repo, answer=answer)
        self.assertEqual(done["status"], "complete")
        return done

    def run_report(self, *args):
        result = self.main("report", *args, repo=self.repo)
        self.assertEqual(result.code, 0, "report %s\n%s%s" % (args, result.out, result.err))
        return result.out

    def text(self, name):
        with open(os.path.join(self.R, name), encoding="utf-8") as stream:
            return stream.read()

    def assertEnglish(self, text, what):
        found = HANGUL.search(text)
        if found:
            self.fail("Korean in %s: %r" % (what, text[max(0, found.start() - 60):found.end() + 60]))


class Reports(LanguageCase):
    def test_r13_ac1_reports_of_an_en_home_are_english(self):
        self.use("en")
        # Two checks in two areas, so that the sections on priorities, changes and resolved findings appear too.
        self.check({"lib": [{}], "app": [{"severity": "low"}]}, tools=[FAILED_TOOL])
        self.put(self.repo, "lib/value.py", 'def read(): return "fixed"\n')
        self.commit(self.repo, "fix")
        self.check({"lib": [{"rule": "new-cause", "severity": "critical"}]}, tools=[FAILED_TOOL])

        render = importlib.import_module("render")
        printed = []

        def fake_pdf(document, target):
            printed.append(document)
            with open(target, "wb") as stream:
                stream.write(b"%PDF-1.4\n%%EOF\n")

        outputs = {}
        self.run_report("html")
        outputs["report.html"] = self.text("report.html")
        self.run_report("markdown")
        outputs["report.md"] = self.text("report.md")
        outputs["cli"] = self.run_report("cli")
        for filters in (["--status", "all"], ["--status", "resolved"], ["--severity", "low"], ["--summary"],
                        ["--area", "no-such-area"]):
            name = " ".join(filters)
            outputs["cli " + name] = self.run_report("cli", *filters)
            self.run_report("html", *filters)
            outputs["selection.html " + name] = self.text("selection.html")
            self.run_report("markdown", *filters)
            outputs["selection.md " + name] = self.text("selection.md")
        with mock.patch.object(render, "browser", lambda *a, **k: "/fake/chrome"), \
                mock.patch.object(render, "pdf", fake_pdf):
            self.run_report("pdf")
        outputs["pdf document"] = printed[-1]
        for name, text in outputs.items():
            with self.subTest(name):
                self.assertEnglish(text, name)
        for label in ("Critical 1", "High 0", "Medium 0", "Low 1"):
            self.assertRegex(outputs["cli"], label + r"(?!\d)")

    def test_r13_ac2_report_of_a_ko_home_is_korean(self):
        self.use("ko")
        self.check({"lib": [{}], "app": [{}]})
        self.run_report("html")
        document = self.text("report.html")
        headings = re.findall(r"<h[1-6][^>]*>(.*?)</h[1-6]>", document, re.S)
        for title in ("먼저 살펴볼 문제", "검토 결과"):
            self.assertTrue([h for h in headings if title in h], "no section %s: %r" % (title, headings))


class Messages(LanguageCase):
    # A state.json of the old engine: it has no `snapshot` key (C6).
    OLD = '{"version": 1, "run": "20260101T000000Z-00000000", "status": "complete"}'

    def test_r13_ac3_the_guidance_without_a_finished_check_follows_the_language(self):
        for records in ("none", "old"):
            for language in ("en", "ko"):
                with self.subTest(language=language, records=records):
                    self.use(language)
                    if records == "old":
                        self.put(self.R, "state.json", self.OLD)
                    result = self.hk("report", repo=self.repo)
                    self.assertEqual(result.code, 2, result.out + result.err)
                    self.assertIn("health-check", result.err)
                    if language == "en":
                        self.assertEnglish(result.out + result.err, "the message")
                    else:
                        self.assertRegex(result.err, HANGUL)

    def test_r13_ac3_refusals_after_a_check_are_english_in_an_en_home(self):
        self.use("en")
        self.check({"lib": [{}]})
        render = importlib.import_module("render")
        with mock.patch.object(render, "browser", return_value=None):
            refused = {"pdf without a browser": self.main("report", "pdf", repo=self.repo),
                       "restore of an unknown id": self.main("restore", "HK-0000000000", repo=self.repo)}
        for name, result in refused.items():
            with self.subTest(name):
                self.assertEqual(result.code, 2, result.out + result.err)
                self.assertTrue(result.err.strip())
                self.assertEnglish(result.out + result.err, name)

    def test_r13_ac4_show_tells_the_reviewer_the_language_of_the_home(self):
        parallel = importlib.import_module("parallel")
        for language, other in (("en", "ko"), ("ko", "en")):
            with self.subTest(language):
                self.use(language)
                with self.tools(), mock.patch.object(parallel, "sample", lambda *a, **k: (0.2, 50)):
                    planned = self.ok(self.main("plan", repo=self.repo))
                    self.ok(self.main("start", planned["run"], repo=self.repo))
                    task = self.ok(self.main("next", repo=self.repo))["tasks"][0]["task"]
                result = self.hk("show", task, repo=self.repo)
                self.assertEqual(result.code, 0, result.err)
                lines = result.out.splitlines()
                self.assertIn('language "%s"' % language, lines)
                self.assertNotIn('language "%s"' % other, lines)

    def test_r13_ac5_both_languages_have_the_same_phrases(self):
        messages = importlib.import_module("messages")
        en, ko = set(messages.STR["en"]), set(messages.STR["ko"])
        self.assertTrue(en)
        self.assertEqual(en, ko, "only en: %s, only ko: %s" % (sorted(en - ko), sorted(ko - en)))


if __name__ == "__main__":
    unittest.main()
