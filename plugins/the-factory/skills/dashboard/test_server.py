import http.client
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(1, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "scripts"))
import server  # noqa: E402

HOME = os.path.join(os.path.dirname(os.path.abspath(__file__)), "tests", "fixtures", "home")
B3 = "block:01a2f000-0000-7000-8000-000000000003"
B4 = "block:01a2f000-0000-7000-8000-000000000004"
ORCH = "block:01a2f000-0000-7000-8000-0000000000aa"

PERMISSION_CAPTURE = """\
⏺ Bash(pnpm add @floating-ui/react)
╭──────────────────────────────────────────────╮
│ Bash command                                 │
│                                              │
│   pnpm add @floating-ui/react                │
│                                              │
│ Do you want to proceed?                      │
│ ❯ 1. Yes                                     │
│   2. Yes, and don't ask again for pnpm add   │
│   3. No, and tell Claude what to do (esc)    │
╰──────────────────────────────────────────────╯
"""
EDIT_CAPTURE = """\
 Edit file web/src/search/Facets.tsx
 Do you want to make this edit to Facets.tsx?
 ❯ 1. Yes
   2. Yes, allow all edits during this session (shift+tab)
   3. No, and tell Claude what to do differently (esc)
"""
QUESTION_CAPTURE = """\
 ☐ Retention

 How long should audit entries be kept?

 ❯ 1. 90 days
   2. 1 year
   3. Type something.

 Enter to select · ↑/↓ to navigate · Esc to cancel
"""
WORKING_CAPTURE = """\
⏺ Bash(pnpm test facets)
  ⎿  Running…

✻ Thinking… (esc to interrupt)
"""


class FakeRex:
    """Runner for server.Rex: answers `rex block ls`, `rex capture`, `rex focus`."""

    def __init__(self, available=True):
        self.available = available
        self.focused = []
        self.captures = {B3: WORKING_CAPTURE, B4: PERMISSION_CAPTURE}

    def __call__(self, args):
        if not self.available:
            raise FileNotFoundError("rex")
        if args[:2] == ["rex", "ls"]:
            return 0, json.dumps({"sessions": [{"session_id": "session:a"}, {"session_id": "session:b"}]})
        if args[:3] == ["rex", "block", "ls"]:
            ids = {"session:a": [ORCH], "session:b": [B3, B4]}[args[4]]
            return 0, json.dumps({"blocks": [{"block_id": i, "label": "x"} for i in ids]})
        if args[:2] == ["rex", "capture"]:
            return 0, self.captures.get(args[3], "")
        if args[:2] == ["rex", "focus"]:
            self.focused.append(args[2])
            return 0, ""
        return 1, ""


class ParserTests(unittest.TestCase):
    def test_table(self):
        rows = server.parse_table(["x", "| a | b |", "| --- | --- |", "| 1 | 2 |", "| 3 |", "", "| z |"])
        self.assertEqual(rows, [{"a": "1", "b": "2"}, {"a": "3", "b": ""}])

    def test_kv_first_wins_and_ignores_indented(self):
        self.assertEqual(server.parse_kv("a: 1\n  b: 2\na: 3\nc:"), {"a": "1", "c": ""})

    def test_state_model_effort_and_panes(self):
        st, errs = server.parse_state(server.read(os.path.join(HOME, ".the-factory", "search-facets", "STATE.md")))
        self.assertEqual(errs, [])
        self.assertEqual((st["phase"], st["attempt"], st["scale"]), ("build", 3, "M"))
        self.assertEqual(len(st["tasks"]), 6)
        t4 = st["tasks"][3]
        self.assertEqual((t4["model"], t4["effort"]), ("sonnet", "medium"))
        self.assertIsNone(st["tasks"][5]["work"])
        self.assertEqual(st["panes"][0], (B3, "t3-implementer"))

    def test_malformed_state(self):
        st, errs = server.parse_state("garbage\n| a |\nattempt: three\n## Tasks\n| id |\n| zz |")
        self.assertIsNone(st["phase"])
        self.assertIsNone(st["attempt"])
        self.assertTrue(any("phase" in e for e in errs))
        self.assertTrue(any("attempt" in e for e in errs))

    def test_started_at_is_word_match(self):
        log = server.parse_log("2026-01-01T00:00:00Z build t10 started\n2026-01-01T00:01:00Z build t1 started\n")
        self.assertEqual(server.started_at("t1", log), "2026-01-01T00:01:00Z")
        self.assertIsNone(server.started_at("t9", log))

    def test_attempt(self):
        rep = server.parse_attempt(server.read(os.path.join(HOME, ".the-factory", "checkout-retry", "attempts", "2.md")))
        self.assertEqual(len(rep["acs"]), 10)
        self.assertEqual(server.ac_counts(rep["acs"]),
                         {"ac_total": 10, "ac_pass": 9, "ac_fail": 0, "ac_unverified": 1})
        self.assertEqual(rep["decision"], "pending")
        self.assertIsNone(rep["feedback"])
        self.assertEqual(len(rep["risks"]), 2)
        self.assertEqual(len(rep["human_checks"]), 2)
        self.assertEqual(rep["look_first"][0]["location"], "api/src/payments/retry.ts:42")
        self.assertEqual(rep["repos"][0]["tree"], "a3f91c2e6b0d")

    def test_korean_templates(self):
        ko = os.path.join(os.path.dirname(HOME), "ko")
        rep = server.parse_attempt(server.read(os.path.join(ko, "attempt.md")))
        self.assertTrue(rep["summary"].startswith("실패한 카드 결제"))
        self.assertEqual(server.ac_counts(rep["acs"]),
                         {"ac_total": 3, "ac_pass": 2, "ac_fail": 0, "ac_unverified": 1})
        self.assertEqual(rep["acs"][0]["evidence"], "`pnpm test retry` 11개 통과")
        self.assertEqual((len(rep["not_verified"]), len(rep["risks"]), len(rep["human_checks"])), (1, 1, 2))
        self.assertEqual(rep["look_first"][0]["location"], "api/src/payments/retry.ts:42")
        self.assertEqual(len(rep["assumptions"]), 1)
        self.assertEqual(rep["simplification"], "실행 안 함.")
        self.assertEqual(rep["decision"], "pending")
        project = server.parse_project(server.read(os.path.join(ko, "PROJECT.md")))
        self.assertEqual((project["repos"], project["language"], project["max_attempts"]), (["api"], "ko", 5))

    def test_multiline_feedback(self):
        rep = server.parse_attempt(server.read(os.path.join(HOME, ".the-factory", "checkout-retry", "attempts", "1.md")))
        self.assertEqual(rep["feedback"], "Retries are not idempotent across tabs.\nStore the key before calling the provider.")

    def test_permission_detection(self):
        self.assertEqual(server.classify_capture(PERMISSION_CAPTURE)[:2], ("permission", "Do you want to proceed?"))
        self.assertEqual(server.classify_capture(EDIT_CAPTURE)[:2],
                         ("permission", "Do you want to make this edit to Facets.tsx?"))
        self.assertEqual(server.classify_capture(QUESTION_CAPTURE)[:2],
                         ("permission", "How long should audit entries be kept?"))
        state, ask, last = server.classify_capture(WORKING_CAPTURE)
        self.assertEqual((state, ask, last), ("working", None, "✻ Thinking… (esc to interrupt)"))
        self.assertEqual(server.classify_capture(""), ("working", None, None))


class TaskDetailTests(unittest.TestCase):
    """What a task is, read from the planner's briefs, the spec and the task's work file."""

    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp)
        shutil.copytree(os.path.join(HOME, ".the-factory"), os.path.join(self.tmp, ".the-factory"))
        self.tdir = os.path.join(self.tmp, ".the-factory", "search-facets")

    def tasks(self):
        st, _ = server.parse_state(server.read(os.path.join(self.tdir, "STATE.md")))
        return {t["id"]: t for t in server.describe_tasks(self.tdir, st["tasks"])}

    def test_summary_is_the_goal_of_the_planners_brief(self):
        t1 = self.tasks()["t1"]
        self.assertEqual(t1["summary"], "Add per-brand, per-price-band and per-rating counts to the search response.")
        self.assertEqual(t1["brief_source"], "planner")
        self.assertIn("Out of scope: the index rebuild (t2) and caching (t6).", t1["brief"])
        self.assertNotIn("### t2", t1["brief"])

    def test_brief_without_a_goal_line_is_summarised_by_its_first_line(self):
        self.assertEqual(self.tasks()["t5"]["summary"],
                         "Write tests for the panel and the chips from the spec, not from the components.")

    def test_a_contract_heading_is_not_a_brief(self):
        briefs = server.parse_briefs("## Contracts\n### t3 <-> t4\nshared hook\n## Briefs\n### T3\nGoal: panel\n", ["t3", "t4"])
        self.assertEqual(briefs, {"t3": "Goal: panel"})

    def test_task_without_a_brief_is_summarised_by_its_requirement(self):
        t6 = self.tasks()["t6"]
        self.assertIsNone(t6["brief"])
        self.assertEqual(t6["summary"], "R2 Facet index")

    def test_requirements_carry_the_acs_the_task_covers_without_the_verify_method(self):
        t3 = self.tasks()["t3"]
        self.assertEqual(t3["requirements"], [{"id": "R3", "title": "Facet panel in the web search page", "acs": [
            {"id": "R3-AC1", "text": "choosing a facet updates the result list and the URL"},
            {"id": "R3-AC2", "text": "the panel is usable with the keyboard alone"}]}])
        spec = server.parse_spec("### R1 Title\n- R1-AC1: a\n- R1-AC2: b — verify: `x` -> y\n")
        whole = server.task_requirements("R1, R9-AC1", spec)
        self.assertEqual([a["id"] for a in whole[0]["acs"]], ["R1-AC1", "R1-AC2"])
        self.assertEqual(whole[1], {"id": "R9", "title": None, "acs": [{"id": "R9-AC1", "text": None}]})

    def test_korean_spec_and_brief(self):
        spec = server.parse_spec("### R1 검색 필터\n- R1-AC1: 브랜드별 개수를 돌려준다 — 검증 (api): `pnpm test` -> 통과\n")
        self.assertEqual(spec["R1"], {"title": "검색 필터", "acs": {"R1-AC1": "브랜드별 개수를 돌려준다"}})
        self.assertEqual(server.brief_goal("목표: 필터 패널 구현\n범위 밖: 칩"), "필터 패널 구현")

    def test_result_comes_from_the_work_file_of_a_started_task(self):
        tasks = self.tasks()
        self.assertEqual(tasks["t1"]["result"], {"status": "DONE", "root_cause": None, "not_done": None, "per_ac": [
            "R1-AC1: done — api/src/search/facets.ts:41", "R1-AC2: done — api/src/search/facets.ts:58"]})
        self.assertIsNone(tasks["t3"]["result"])  # running, nothing written yet
        self.assertIsNone(tasks["t6"]["result"])  # todo

    def test_fix_task_is_described_by_its_brief_file_and_root_cause(self):
        with open(os.path.join(self.tdir, "STATE.md")) as f:
            state = f.read()
        row = "| t7 | api | R2-AC2 | implementer | sonnet / high | api/src/search/cache.ts | - | no | done | yes | - |\n"
        with open(os.path.join(self.tdir, "STATE.md"), "w") as f:
            f.write(state.replace("| t6 | api ", row + "| t6 | api ", 1))
        with open(os.path.join(self.tdir, "work", "t7-implementer.brief.md"), "w") as f:
            f.write("Topic: search-facets    Task: t7    Language: en\nGoal: Fix the cache key so two queries do not share counts.\n")
        with open(os.path.join(self.tdir, "work", "t7-implementer.md"), "w") as f:
            f.write("STATUS: DONE\n## Root cause\napi/src/search/cache.ts:12 — key left out the query\n## Commands run\n")
        t7 = self.tasks()["t7"]
        self.assertEqual((t7["brief_source"], t7["summary"]),
                         ("brief file", "Fix the cache key so two queries do not share counts."))
        self.assertEqual(t7["result"]["root_cause"], "api/src/search/cache.ts:12 — key left out the query")

    def test_work_path_that_leaves_the_work_directory_is_not_read(self):
        with open(os.path.join(self.tdir, "secret.md"), "w") as f:
            f.write("STATUS: DONE\n")
        self.assertIsNone(server.work_file(self.tdir, "../search-facets/secret.md"))
        self.assertIsNone(server.work_file(self.tdir, os.path.join(self.tdir, "secret.md")))
        self.assertIsNotNone(server.work_file(self.tdir, "work/t1-implementer.md"))

    def test_long_brief_is_cut(self):
        briefs = server.parse_briefs("### t1\n" + "x" * 9000, ["t1"])
        self.assertLessEqual(len(briefs["t1"]), server.TEXT_LIMIT + 2)

    def test_topic_without_spec_or_work_still_lists_its_tasks(self):
        tdir = os.path.join(self.tmp, ".the-factory", "checkout-retry")
        os.remove(os.path.join(tdir, "spec.md"))
        shutil.rmtree(os.path.join(tdir, "work"))
        st, _ = server.parse_state(server.read(os.path.join(tdir, "STATE.md")))
        t1 = server.describe_tasks(tdir, st["tasks"])[0]
        self.assertEqual((t1["title"], t1["summary"], t1["brief"], t1["result"]), (None, None, None, None))
        self.assertEqual(t1["requirements"][0], {"id": "R1", "title": None, "acs": [
            {"id": "R1-AC1", "text": None}, {"id": "R1-AC2", "text": None}, {"id": "R1-AC3", "text": None}]})


class HumanViewTests(unittest.TestCase):
    """What a person reads on a topic: its goal, where it is, the order of its tasks, events, the result."""

    def topic(self, name, home=HOME):
        state = server.build_state(home, server.Rex(runner=FakeRex()))
        return next(t for t in state["topics"] if t["name"] == name)

    def test_goal_and_non_goals_come_from_the_spec(self):
        t = self.topic("search-facets")
        self.assertEqual(t["goal_line"], "Shoppers narrow search results by brand, price band and rating without a full page reload.")
        self.assertEqual(t["non_goals"], ["Facets on the category pages.", "Saving a facet selection per shopper."])
        cr = self.topic("checkout-retry")
        self.assertEqual(cr["spec_status"], "confirmed")
        self.assertTrue(cr["goal"].endswith("the chosen delivery slot."))
        self.assertEqual(cr["goal_line"], "A shopper whose card payment fails can retry from the checkout page without being charged twice.")

    def test_korean_spec_headings_and_template_placeholders(self):
        intro = server.parse_spec_intro("status: draft\n## 목표\n\n판을 만든다. 둘째 문장.\n\n## 범위 밖\n\n- 색과 글꼴\n- 없음\n")
        self.assertEqual((intro["goal_line"], intro["non_goals"]), ("판을 만든다.", ["색과 글꼴"]))
        empty = server.parse_spec_intro("## Goal\n\n<one paragraph>\n\n## Non-goals\n\n- <item>\n")
        self.assertEqual((empty["goal"], empty["goal_line"], empty["non_goals"]), (None, None, []))

    def test_stage_folds_the_ten_phases_into_six_steps(self):
        self.assertEqual([server.stage_of(p) for p in ("interview", "simplify", "awaiting-human", "approved", "nope", None)],
                         ["spec", "build", "report", "ship", None, None])
        self.assertEqual(self.topic("search-facets")["stage"], "build")

    def test_progress_counts_tasks_and_leaves_retired_ones_out(self):
        self.assertEqual(self.topic("search-facets")["progress"], {"total": 6, "done": 2, "running": 3, "blocked": 0, "todo": 1})
        tasks = [{"status": s} for s in ("done", "retired", "blocked", None)]
        self.assertEqual(server.task_progress(tasks), {"total": 3, "done": 1, "running": 0, "blocked": 1, "todo": 0})

    def test_task_title_is_the_planners_heading_then_the_goal(self):
        tasks = {t["id"]: t for t in self.topic("search-facets")["tasks"]}
        self.assertEqual(tasks["t3"]["title"], "Facet panel on the search page")
        self.assertEqual(tasks["t4"]["title"], "Chips for the active facets")  # `### t4: <title>`
        self.assertEqual(tasks["t1"]["title"], "Add per-brand, per-price-band and per-rating counts to the search response.")
        self.assertIsNone(tasks["t6"]["title"])  # no brief: the screen falls back to the requirement titles
        self.assertEqual(tasks["t6"]["summary"], "R2 Facet index")
        self.assertIn("Out of scope: the chip row", tasks["t3"]["brief"])  # a titled heading still opens the brief

    def test_a_contract_heading_has_no_title(self):
        titles = server.brief_titles("### t3 <-> t4\n### t3 ↔ t4\n### T3 Panel\n### C1 shared types\n", ["t3", "t4"])
        self.assertEqual(titles, {"t3": "Panel"})

    def test_levels_follow_after_and_survive_a_cycle(self):
        tasks = {t["id"]: t for t in self.topic("search-facets")["tasks"]}
        self.assertEqual([tasks[i]["level"] for i in ("t1", "t2", "t3", "t6")], [0, 1, 1, 2])
        self.assertEqual(tasks["t6"]["deps"], ["t2"])
        loop = server.order_tasks([{"id": "a", "after": "b, zz"}, {"id": "b", "after": "a"}, {"id": None, "after": None}])
        self.assertEqual(loop[0]["deps"], ["b"])
        self.assertTrue(all(isinstance(t["level"], int) for t in loop))

    def test_task_rows_moved_to_the_log_are_still_tasks(self):
        t = self.topic("rate-limit-v2")
        self.assertEqual([k["id"] for k in t["tasks"]], ["t1", "t2", "t3"])
        self.assertEqual(t["progress"]["done"], 3)
        self.assertFalse(any(e["time"].startswith("|") for e in t["log"]))

    def test_fix_task_says_what_it_repairs(self):
        t3 = next(k for k in self.topic("rate-limit-v2")["tasks"] if k["id"] == "t3")
        self.assertEqual((t3["is_fix"], t3["fix_for"], t3["title"]),
                         (True, "t2", "Retry-After header is missing on the 429 answer"))
        log = server.parse_log("2026-01-01T00:00:00+0900 build T10 PARTIAL->done: 2 failures in hub.test.ts; added fix task T25 (no fix-round)\n"
                               "2026-01-01T00:01:00+0900 build T23 PARTIAL->done (bca314a): types fail -> fix task T28\n")
        notes = server.fix_notes(log, ["T10", "T23", "T25", "T28"])
        self.assertEqual(notes["T25"], {"for": "T10", "why": "2 failures in hub.test.ts"})
        self.assertEqual(notes["T28"], {"for": "T23", "why": "types fail"})
        self.assertEqual(log[0]["time"], "2026-01-01T00:00:00+09:00")  # a form browsers read

    def test_timeline_keeps_events_and_counts_routine_lines_together(self):
        log = server.parse_log("\n".join("2026-01-01T00:0%d:00Z %s" % (i, l) for i, l in enumerate([
            "build T1 started in pane", "build T2 started in pane", "build T1 DONE (abc), git agrees",
            "build T1 merged into factory/x", "build T2 PARTIAL->done: 2 tests fail; added fix task T3",
            "build T3 started", "verify v1-verifier started in pane",
            "verify gate ok; v1-verifier DONE: 5 PASS, 1 UNVERIFIED, 0 FAIL",
            "report attempts/1.md written", "awaiting-human human: approve"])))
        events = server.timeline(log, ["T1", "T2", "T3"])
        self.assertEqual([e["kind"] for e in events], ["you", "report", "result", "progress", "progress", "fix", "progress"])
        first = events[-1]
        self.assertEqual((first["started"], first["done"], first["merged"]), (["T1", "T2"], ["T1"], ["T1"]))
        self.assertEqual(events[3]["started"], ["v1-verifier"])  # an agent that is not a task is named as it is
        self.assertEqual(events[5]["tasks"], ["T2", "T3"])
        self.assertEqual(server.timeline(server.parse_log("garbage line\n2026 x\n"), []),
                         [{"time": "2026", "phase": "x", "kind": "note", "text": "", "tasks": []},
                          {"time": "garbage", "phase": "line", "kind": "note", "text": "", "tasks": []}])

    def test_result_counts_risks_by_severity(self):
        a = self.topic("checkout-retry")["attempts"][0]
        self.assertEqual(a["risks"], {"high": 0, "medium": 1, "low": 1, "other": 0})
        self.assertEqual(a["look_first"][0]["location"], "api/src/payments/retry.ts:42")
        self.assertEqual(len(a["not_verified"]), 1)
        self.assertEqual(self.topic("rate-limit-v2")["attempts"][0]["not_verified"], [])  # "none" is not an item
        self.assertEqual(server.risk_counts(["HIGH a", "높음 b", "**Low** c", "something"]),
                         {"high": 2, "medium": 0, "low": 1, "other": 1})

    def test_each_topic_carries_what_waits_on_the_human_and_what_to_do(self):
        cr = self.topic("checkout-retry")["waiting"]
        self.assertEqual([w["kind"] for w in cr], ["decision"])
        self.assertIn("approve", cr[0]["action"])
        spec = self.topic("admin-audit-log")["waiting"][0]
        self.assertEqual((spec["kind"], spec["command"]), ("spec", "/the-factory:spec admin-audit-log"))
        self.assertEqual(self.topic("rate-limit-v2")["waiting"], [])

    def test_blocked_task_and_approved_topic_wait_on_the_human(self):
        tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, tmp)
        shutil.copytree(os.path.join(HOME, ".the-factory"), os.path.join(tmp, ".the-factory"))
        sf = os.path.join(tmp, ".the-factory", "search-facets")
        text = server.read(os.path.join(sf, "STATE.md")).replace("| yes | running | no | work/t3", "| yes | blocked | no | work/t3")
        with open(os.path.join(sf, "STATE.md"), "w") as f:
            f.write(text)
        with open(os.path.join(sf, "work", "t3-implementer.md"), "w") as f:
            f.write("STATUS: BLOCKED\n## Not done / blocked\nThe design tokens package is missing.\n")
        rl = os.path.join(tmp, ".the-factory", "rate-limit-v2", "STATE.md")
        with open(rl, "w") as f:
            f.write(server.read(os.path.join(HOME, ".the-factory", "rate-limit-v2", "STATE.md")).replace("phase: shipped", "phase: approved"))
        blocked = next(w for w in self.topic("search-facets", tmp)["waiting"] if w["kind"] == "blocked")
        self.assertEqual((blocked["task"], blocked["detail"]), ("t3", "The design tokens package is missing."))
        self.assertIn("work/t3-implementer.md", blocked["action"])
        ship = self.topic("rate-limit-v2", tmp)["waiting"]
        self.assertEqual([(w["kind"], w["command"]) for w in ship], [("ship", "/the-factory:ship rate-limit-v2")])

    def test_time_and_cost_come_from_usage_jsonl(self):
        t = self.topic("search-facets")
        u = t["usage"]
        self.assertEqual((u["total"]["runs"], u["total"]["seconds"]), (9, 24456))
        self.assertAlmostEqual(u["total"]["cost_usd"], 7.328)
        self.assertEqual(u["wall"]["seconds"], 19118)  # 08:40:02 to 13:58:40, less than the agent time added up
        self.assertEqual([r["task"] for r in u["running"]], ["t3", "t4", "t5"])
        self.assertEqual(u["roles"]["implementer"]["runs"], 3)
        self.assertEqual(u["sources"], ["claude-code", "estimate"])
        tasks = {k["id"]: k for k in t["tasks"]}
        self.assertEqual((tasks["t2"]["usage"]["runs"], tasks["t2"]["usage"]["seconds"]), (2, 1825))
        self.assertAlmostEqual(tasks["t2"]["usage"]["cost_usd"], 1.425)
        self.assertIsNone(tasks["t6"]["usage"])
        self.assertNotIn("usage", self.topic("admin-audit-log"))

    def test_a_new_usage_line_changes_the_watch_signature(self):
        tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, tmp)
        shutil.copytree(os.path.join(HOME, ".the-factory"), os.path.join(tmp, ".the-factory"))
        before = server.watch_signature(tmp)
        with open(os.path.join(tmp, ".the-factory", "search-facets", "usage.jsonl"), "a") as f:
            f.write("not json\n")
        self.assertNotEqual(server.watch_signature(tmp), before)
        self.assertEqual(self.topic("search-facets", tmp)["usage"]["total"]["runs"], 9)  # a bad line is skipped

    def test_old_topic_without_the_new_files_still_opens(self):
        t = self.topic("admin-audit-log")
        self.assertEqual((t["tasks"], t["progress"]["total"], t["stage"]), ([], 0, "spec"))
        tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, tmp)
        shutil.copytree(os.path.join(HOME, ".the-factory"), os.path.join(tmp, ".the-factory"))
        cr = os.path.join(tmp, ".the-factory", "checkout-retry")
        os.remove(os.path.join(cr, "spec.md"))
        os.remove(os.path.join(cr, "LOG.md"))
        shutil.rmtree(os.path.join(cr, "work"))
        t = self.topic("checkout-retry", tmp)
        self.assertNotIn("errors", t)
        self.assertEqual((t["goal"], t["goal_line"], t["non_goals"], t["timeline"]), (None, None, [], []))
        self.assertEqual([k["title"] for k in t["tasks"]], [None] * 4)


# Two sections as scripts/health.py writes them, one per language.
KO_LEDGER = """\
## api
마지막 점검: 2026-12-29, 커밋 abc1234, 에이전트 비용 $1.20, 다음 ID H11
검토 상태: 못 읽은 파일 2개

### 열린 항목
| ID | 심각도 | 제목 | 위치 | 종류 | 찾은 방법 | 처음 발견 | 열린 점검 수 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| H7 | P0 | 만료된 토큰이 통과함 | `auth/jwt.py` verify | security | review | 2026-12-21 | 2 |
| H10 | P2 | F841 · 43곳 | `-` F841 | maintenance | lint | 2026-12-29 | 1 |

### 무시한 항목
| ID | 위치 | 종류 | 찾은 방법 | 이유 |
| --- | --- | --- | --- | --- |
| H2 | `a.py` - | maintenance | review | 그대로 둠 |

### 항목 상세

#### H7
문제: `verify`가 `exp`를 보지 않는다.
고칠 방향: 옵션을 지운다.
근거:
- `auth/jwt.py:88` `jwt.decode(raw)`
  - exp never read
- `auth/jwt.py:90` `return True`

#### H10
근거: 43곳 중 1곳:
- `a.py:1` `x = 1`
다시 뽑기: `ruff check . | head`
"""
EN_LEDGER = """\
## api
Last check: 2026-12-29, commit abc1234, agent cost $1.20, next ID H11
Coverage: 2 files not read

### Open items
| ID | Severity | Title | Location | Kind | Found by | First seen | Checks open |
| --- | --- | --- | --- | --- | --- | --- | --- |
| H7 | P0 | Expired tokens are accepted | `auth/jwt.py` verify | security | review | 2026-12-21 | 2 |
| H10 | P2 | F841 · 43 places | `-` F841 | maintenance | lint | 2026-12-29 | 1 |

### Ignored items
| ID | Location | Kind | Found by | Reason |
| --- | --- | --- | --- | --- |
| H2 | `a.py` - | maintenance | review | on purpose |

### Item details

#### H7
Problem: `verify` skips `exp`.
Fix: Remove the option.
Evidence:
- `auth/jwt.py:88` `jwt.decode(raw)`
  - exp never read
- `auth/jwt.py:90` `return True`

#### H10
Evidence: 43 places, first 1:
- `a.py:1` `x = 1`
Rerun: `ruff check . | head`
"""
# HEALTH.md of 1.6.0: six columns, and a list of what was not read.
OLD_LEDGER = """\
## api
마지막 점검: 2026-12-28, 커밋 6456ad3, 에이전트 비용 $0.51, 다음 ID H8

### 열린 항목
| ID | 심각도 | 위치 | 종류 | 문제가 되는 상황 | 처음 발견 |
| --- | --- | --- | --- | --- | --- |
| H3 | P1 | `src/a.py` load | bug | 빈 입력이면 죽음 | 2026-12-21 |

### 무시한 항목
| ID | 위치 | 종류 | 이유 |
| --- | --- | --- | --- |
| H2 | `a.py` - | maintenance | 그대로 둠 |

### 아직 못 읽은 범위
- src/a.py L10-90
- 그 밖에 3개
"""


HEALTH_ITEM = {
    "severity": "P1", "title": "Dies on empty input", "path": "a.py", "function": "load", "kind": "bug",
    "source": "review", "since": "2026-12-29", "checks": 1, "problem": "It dies", "fix": "Check first", "rerun": "",
    "evidence": [{"path": "a.py", "line": 1, "code": "x = 1", "note": "here"}], "evidence_total": 1}


class HealthTests(unittest.TestCase):
    """HEALTH.md, the ledger /the-factory:check-health writes in the home's language."""

    def setUp(self):
        self.home = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.home, True)
        shutil.copytree(os.path.join(HOME, ".the-factory"), os.path.join(self.home, ".the-factory"))
        self.ledger = os.path.join(self.home, ".the-factory", "HEALTH.md")

    def put(self, text):
        with open(self.ledger, "w", encoding="utf-8") as f:
            f.write(text)

    def build(self, *repos):
        return server.build_health(self.home, {"repos": list(repos)})

    def test_korean_ledger(self):
        (api,) = server.parse_health(KO_LEDGER)
        self.assertEqual((api["name"], api["checked"], api["commit"]), ("api", "2026-12-29", "abc1234"))
        self.assertEqual((api["cost"], api["coverage"], api["ignored"]), ("$1.20", "못 읽은 파일 2개", 1))
        self.assertEqual([(i["id"], i["sev"], i["source"], i["checks"]) for i in api["items"]],
                         [("H7", "P0", "review", 2), ("H10", "P2", "lint", 1)])
        self.assertEqual(api["items"][0], {
            "id": "H7", "sev": "P0", "title": "만료된 토큰이 통과함", "path": "auth/jwt.py", "function": "verify",
            "kind": "security", "source": "review", "since": "2026-12-21", "checks": 2,
            "problem": "`verify`가 `exp`를 보지 않는다.", "fix": "옵션을 지운다.", "rerun": "", "span": None,
            "evidence_total": 2,
            "evidence": [{"path": "auth/jwt.py", "line": 88, "code": "jwt.decode(raw)", "note": "exp never read"},
                         {"path": "auth/jwt.py", "line": 90, "code": "return True", "note": ""}]})
        self.assertEqual((api["items"][1]["evidence_total"], api["items"][1]["rerun"]), (43, "ruff check . | head"))

    def test_english_ledger_reads_the_same(self):
        (en,), (ko,) = server.parse_health(EN_LEDGER), server.parse_health(KO_LEDGER)
        self.assertEqual((en["coverage"], en["items"][0]["title"], en["items"][0]["problem"], en["items"][0]["fix"]),
                         ("2 files not read", "Expired tokens are accepted", "`verify` skips `exp`.", "Remove the option."))
        for part in (en, ko):
            part.pop("coverage")
            for item in part["items"]:
                for key in ("title", "problem", "fix"):
                    item.pop(key)
        self.assertEqual(en, ko)

    def test_coverage_is_the_text_of_its_line_or_empty(self):
        line = "검토 상태: 못 읽은 파일 2개\n"
        self.assertEqual(server.parse_health(KO_LEDGER.replace(line, "검토 상태: 전체를 읽음\n"))[0]["coverage"], "전체를 읽음")
        self.assertEqual(server.parse_health(KO_LEDGER.replace(line, ""))[0]["coverage"], "")

    def test_ledger_of_1_6_0(self):
        (api,) = server.parse_health(OLD_LEDGER)
        (item,) = api["items"]
        self.assertEqual((item["title"], item["problem"], item["source"], item["checks"], item["since"]),
                         ("빈 입력이면 죽음", "빈 입력이면 죽음", "review", 1, "2026-12-21"))
        self.assertEqual((item["evidence"], item["evidence_total"], api["coverage"], api["ignored"]), ([], 0, "", 1))

    def test_escaped_pipes_are_part_of_the_cell(self):
        text = KO_LEDGER.replace("만료된 토큰이 통과함", r"a \| b").replace("`auth/jwt.py` verify", r"`x\|y.py` f")
        item = server.parse_health(text)[0]["items"][0]
        self.assertEqual((item["title"], item["path"], item["function"]), ("a | b", "x|y.py", "f"))

    def test_an_unknown_value_in_the_first_line_is_blank(self):
        text = KO_LEDGER.replace("2026-12-29, 커밋 abc1234, 에이전트 비용 $1.20", "-, 커밋 -, 에이전트 비용 -")
        (api,) = server.parse_health(text)
        self.assertEqual((api["checked"], api["commit"], api["cost"]), (None, "", ""))

    def test_every_line_that_breaks_the_format_is_named(self):
        for old, new in (("마지막 점검:", "점검:"), ("검토 상태: ", "상태: "), ("| ID | 심각도 |", "| ID | 등급 |"),
                         ("| H7 |", "| H7"), ("| H7 |", "| 7 |"), ("| P0 |", "| P5 |"), ("| security |", "| other |"),
                         ("| 2026-12-21 | 2 |", "| 2026-12-21 | two |"), ("| 2026-12-21 | 2 |", "| 2026-12-21 | %s |" % ("9" * 5000)),
                         ("| H10 |", "| H7 |"), ("| H2 |", "| x |"), ("### 항목 상세", "### 메모"), ("#### H10", "#### H11"),
                         ("#### H10", "#### H7"), ("고칠 방향:", "방향:"), ("- `auth/jwt.py:88`", "- `auth/jwt.py`"),
                         ("근거: 43곳 중 1곳:", "근거: 43곳 중 2곳:"), ("다시 뽑기: `", "다시 뽑기: ")):
            with self.subTest(new=new[:40]):
                self.assertIn(old, KO_LEDGER)
                number = KO_LEDGER[:KO_LEDGER.index(old)].count("\n") + 3  # after two lines the script does not read
                self.put("내 메모\n\n" + KO_LEDGER.replace(old, new, 1))
                self.assertEqual(self.build("api")["repos"][0]["error"], f"HEALTH.md:{number}: cannot read this line")

    def test_repository_without_a_section_was_never_checked(self):
        self.put(KO_LEDGER)
        got = self.build("api", "web")
        self.assertIsNone(got["error"])
        self.assertEqual([(r["name"], r["checked"]) for r in got["repos"]], [("api", "2026-12-29"), ("web", None)])
        self.assertEqual(got["repos"][1], {"name": "web", "checked": None, "commit": "", "cost": "", "coverage": "",
                                           "items": [], "ignored": 0, "error": None})

    def test_a_section_outside_the_repos_table_comes_last(self):
        self.put(EN_LEDGER.replace("## api", "## work/api") + "\n" + KO_LEDGER)
        self.assertEqual([(r["name"], len(r["items"])) for r in self.build("web", "api")["repos"]],
                         [("web", 0), ("api", 2), ("work/api", 2)])

    def test_a_second_section_of_one_name_is_not_read(self):
        """health.py reads and rewrites the first one only."""
        self.put(KO_LEDGER + "\n## api\nmy own notes\n")
        got = self.build("api")
        self.assertEqual((got["error"], [len(r["items"]) for r in got["repos"]]), (None, [2]))

    def test_no_ledger_is_no_error(self):
        got = self.build("api", "web")
        self.assertIsNone(got["error"])
        self.assertEqual([(r["checked"], r["items"]) for r in got["repos"]], [(None, []), (None, [])])
        self.assertFalse(os.path.exists(self.ledger))

    def test_unreadable_ledger_gives_a_reason_and_the_rest_still_works(self):
        self.put(KO_LEDGER.replace("| H7 |", "| H7"))
        state = server.build_state(self.home, server.Rex(runner=FakeRex()))
        self.assertIsNone(state["health"]["error"])
        self.assertRegex(state["health"]["repos"][0]["error"], r"^HEALTH\.md:\d+: ")
        self.assertEqual([(r["name"], r["checked"], r["items"]) for r in state["health"]["repos"]],
                         [("api", None, []), ("web", None, [])])
        self.assertEqual(len(state["topics"]), 4)

    def test_a_section_that_cannot_be_read_leaves_the_others_alone(self):
        self.put(KO_LEDGER.replace("| H7 |", "| H7") + "\n" + EN_LEDGER.replace("## api", "## web"))
        got = self.build("api", "web")
        self.assertIsNone(got["error"])
        self.assertEqual([(r["name"], bool(r["error"]), len(r["items"])) for r in got["repos"]],
                         [("api", True, 0), ("web", False, 2)])

    def test_a_section_that_is_no_repository_is_left_out(self):
        for notes in ("## Notes\nmy own notes\n\n", "## Notes\n\n"):
            for text in (notes + KO_LEDGER, KO_LEDGER + "\n" + notes):
                self.put(text)
                got = self.build("api", "web")
                self.assertIsNone(got["error"])
                self.assertEqual([(r["name"], r["error"], len(r["items"])) for r in got["repos"]],
                                 [("api", None, 2), ("web", None, 0)])

    def test_a_registered_repository_without_a_first_line_is_an_error(self):
        self.put("## api\nmy own notes\n")
        self.assertEqual(self.build("api")["repos"][0]["error"], "HEALTH.md:2: cannot read this line")

    def test_mock_has_the_form_of_the_state(self):
        with open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "ui", "mock", "state.json"),
                  encoding="utf-8") as f:
            mock = json.load(f)["health"]
        self.put(EN_LEDGER)
        real = self.build("api")
        self.assertEqual(mock.keys(), real.keys())
        for repo in mock["repos"]:
            self.assertEqual(repo.keys(), real["repos"][0].keys())
            for item in repo["items"]:
                self.assertEqual(item.keys(), real["repos"][0]["items"][0].keys())
            if repo["checked"]:
                self.assertRegex("Coverage: " + repo["coverage"], server.HEALTH_COVERAGE[0])

    def test_ledger_that_is_not_utf8_or_not_a_file(self):
        with open(self.ledger, "wb") as f:
            f.write(b"## api\n\xff\xfe")
        self.assertEqual(self.build("api")["error"], "HEALTH.md: not UTF-8")
        os.remove(self.ledger)
        os.mkdir(self.ledger)
        got = self.build("api")
        self.assertRegex(got["error"], r"^HEALTH\.md: ")
        self.assertNotIn(self.home, got["error"])
        self.assertEqual([r["name"] for r in got["repos"]], ["api"])

    def test_a_changed_ledger_changes_the_watch_signature(self):
        before = server.watch_signature(self.home)
        self.put(KO_LEDGER)
        self.assertNotEqual(server.watch_signature(self.home), before)


class HttpTests(unittest.TestCase):
    home = HOME

    def setUp(self):
        self.fake = FakeRex()
        self.srv = server.make_server(self.home, 0, rex=server.Rex(runner=self.fake))
        self.port = self.srv.server_address[1]
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()

    def tearDown(self):
        self.srv.shutdown()
        self.srv.server_close()

    def req(self, method, path, body=None, headers=None):
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        c.request(method, path, body=body, headers=headers or {})
        r = c.getresponse()
        data = r.read()
        c.close()
        return r.status, (json.loads(data) if r.getheader("Content-Type") == "application/json" else data)

    def test_state(self):
        code, s = self.req("GET", "/api/state")
        self.assertEqual(code, 200)
        self.assertEqual((s["mode"], s["language"], s["panes_mode"], s["repos"]), ("workspace", "en", "auto", ["api", "web"]))
        self.assertTrue(s["rex"]["available"])
        names = [t["name"] for t in s["topics"]]
        self.assertEqual(sorted(names), ["admin-audit-log", "checkout-retry", "rate-limit-v2", "search-facets"])
        self.assertEqual([w["kind"] for w in s["waiting"]], ["permission", "decision", "spec"])
        self.assertEqual(s["waiting"][0]["pane_id"], B4)
        self.assertEqual(s["waiting"][1]["detail"], "9 of 10 AC pass, 1 not verified")
        sf = next(t for t in s["topics"] if t["name"] == "search-facets")
        self.assertEqual((sf["attempt"], sf["max_attempts"], sf["max_fix_rounds"]), (3, 5, 2))
        self.assertEqual([a["n"] for a in sf["attempts"]], [2, 1])
        self.assertEqual(sf["attempts"][0]["decision"], "rejected")
        self.assertEqual([p["state"] for p in sf["panes"]], ["working", "permission", "gone"])
        t3 = next(t for t in sf["tasks"] if t["id"] == "t3")
        self.assertEqual(t3["started_at"], "2026-12-14T13:46:00Z")
        self.assertEqual(t3["pane"]["state"], "working")
        self.assertIsNone(next(t for t in sf["tasks"] if t["id"] == "t6")["pane"])
        self.assertEqual(t3["summary"], "Build the facet panel on the search page and keep the URL in step with the chosen facets.")
        self.assertEqual(sf["log"][0]["event"], "t5 started in pane t5-test-writer")
        self.assertIsNone(s["health"]["error"])
        self.assertEqual([(r["name"], r["checked"]) for r in s["health"]["repos"]], [("api", None), ("web", None)])

    def test_state_without_rex(self):
        self.fake.available = False
        code, s = self.req("GET", "/api/state")
        self.assertEqual(code, 200)
        self.assertFalse(s["rex"]["available"])
        sf = next(t for t in s["topics"] if t["name"] == "search-facets")
        self.assertEqual({p["state"] for p in sf["panes"]}, {"unknown"})

    def test_attempt(self):
        code, a = self.req("GET", "/api/topics/checkout-retry/attempts/2")
        self.assertEqual(code, 200)
        self.assertEqual((a["topic"], a["n"], a["scale"], a["decision"]), ("checkout-retry", 2, "M", "pending"))
        self.assertTrue(a["markdown"].startswith("# Attempt 2"))
        self.assertEqual(self.req("GET", "/api/topics/checkout-retry/attempts/9")[0], 404)
        self.assertEqual(self.req("GET", "/api/topics/checkout-retry/attempts/x")[0], 404)
        self.assertEqual(self.req("GET", "/api/topics/nope/attempts/1")[0], 404)

    def test_the_logo_is_served_as_svg(self):
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        c.request("GET", "/ui/logo/icon-light.svg")
        r = c.getresponse()
        body = r.read()
        c.close()
        self.assertEqual((r.status, r.getheader("Content-Type")), (200, "image/svg+xml"))
        self.assertIn(b"<svg", body)
        self.assertNotIn(b"<script", body)

    def test_traversal_refused(self):
        for path in ("/api/topics/../attempts/1", "/api/topics/%2e%2e/attempts/1",
                     "/api/topics/wiki/attempts/1", "/api/topics/..%2fcheckout-retry/attempts/1",
                     "/ui/../server.py", "/ui/%2e%2e/server.py", "/ui/..%2fserver.py", "/ui//etc/passwd"):
            code, _ = self.req("GET", path)
            self.assertEqual(code, 404, path)

    def test_foreign_host_refused(self):
        self.assertEqual(self.req("GET", "/api/state", headers={"Host": f"evil.example:{self.port}"})[0], 403)
        self.assertEqual(self.req("GET", "/api/state", headers={"Host": f"localhost:{self.port}"})[0], 200)
        code, _ = self.req("POST", "/api/focus", json.dumps({"pane_id": B3}), {"Host": "evil.example"})
        self.assertEqual(code, 403)
        self.assertEqual(self.fake.focused, [])

    def test_dropped_connection_is_quiet(self):
        import contextlib, io, socket, struct, time
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            s = socket.create_connection(("127.0.0.1", self.port))
            s.setsockopt(socket.SOL_SOCKET, socket.SO_LINGER, struct.pack("ii", 1, 0))  # close sends RST
            s.close()
            time.sleep(0.3)
        self.assertEqual(err.getvalue(), "")

    def test_focus(self):
        hdr = {"Content-Type": "application/json"}
        code, r = self.req("POST", "/api/focus", json.dumps({"pane_id": "block:nope"}), hdr)
        self.assertEqual((code, r["ok"]), (404, False))
        code, r = self.req("POST", "/api/focus", json.dumps({"pane_id": B3}),
                           dict(hdr, Origin="http://evil.example"))
        self.assertEqual((code, r["ok"]), (403, False))
        self.assertEqual(self.fake.focused, [])
        code, r = self.req("POST", "/api/focus", json.dumps({"pane_id": B3}),
                           dict(hdr, Origin=f"http://127.0.0.1:{self.port}"))
        self.assertEqual((code, r), (200, {"ok": True}))
        self.assertEqual(self.fake.focused, [B3])
        self.assertEqual(self.req("POST", "/api/focus", "not json", hdr)[0], 400)

    def test_events_first_message(self):
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        c.request("GET", "/api/events")
        r = c.getresponse()
        self.assertEqual(r.getheader("Content-Type"), "text/event-stream")
        self.assertEqual(r.fp.readline(), b"event: state\n")
        data = r.fp.readline()
        self.assertTrue(data.startswith(b"data: {"))
        self.assertEqual(len(json.loads(data[6:])["topics"]), 4)
        c.close()


class ScreenReviewTests(HttpTests):
    """The ui-reviewer's part of a report, and the screenshots its probe left in work/ui/."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = os.path.join(tmp.name, "home")
        shutil.copytree(HOME, self.home)
        self.ui = os.path.join(self.home, ".the-factory", "checkout-retry", "work", "ui")
        os.makedirs(self.ui)
        with open(os.path.join(self.ui, "checkout-390.png"), "wb") as f:
            f.write(b"\x89PNG fake")
        with open(os.path.join(self.ui, "probe.json"), "w") as f:
            f.write("{}")
        super().setUp()

    def test_state(self):
        pass  # the inherited one reads the unchanged fixture home

    def test_the_report_carries_checks_findings_and_what_was_noticed(self):
        code, r = self.req("GET", "/api/topics/checkout-retry/attempts/2")
        self.assertEqual(code, 200)
        ui = r["ui"]
        self.assertEqual([c["id"] for c in ui["checks"]], ["U%d" % i for i in range(1, 11)])
        self.assertEqual((ui["checks"][1]["name"], ui["checks"][1]["verdict"]), ("overflow", "FAIL"))
        self.assertEqual(len(ui["findings"]), 3)   # two findings and one pre-existing line
        self.assertEqual(len(ui["looks"]), 2)
        self.assertEqual(r["shots"], ["checkout-390.png"])
        _code, s = self.req("GET", "/api/state")
        a = next(t for t in s["topics"] if t["name"] == "checkout-retry")["attempts"][0]
        self.assertEqual((a["ui_total"], a["ui_fail"], a["ui_unverified"], a["ui_looks"]), (10, 2, 0, 2))

    def test_a_report_without_the_section_has_no_checks_and_an_older_attempt_lists_no_shots(self):
        code, r = self.req("GET", "/api/topics/checkout-retry/attempts/1")
        self.assertEqual(code, 200)
        self.assertEqual(r["ui"], {"checks": [], "findings": [], "looks": []})
        self.assertEqual(r["shots"], [])

    def test_only_a_png_of_that_folder_is_served(self):
        code, body = self.req("GET", "/api/topics/checkout-retry/shots/checkout-390.png")
        self.assertEqual((code, body), (200, b"\x89PNG fake"))
        for name in ("probe.json", "..%2F..%2FSTATE.md", "..%2Fplan-planner.md", "missing.png", ".png"):
            code, _ = self.req("GET", "/api/topics/checkout-retry/shots/" + name)
            self.assertEqual(code, 404, name)
        code, _ = self.req("GET", "/api/topics/nope/shots/checkout-390.png")
        self.assertEqual(code, 404)


class MalformedHomeTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        shutil.copytree(os.path.join(HOME, ".the-factory"), os.path.join(self.tmp, ".the-factory"))
        with open(os.path.join(self.tmp, ".the-factory", "search-facets", "STATE.md"), "w") as f:
            f.write("this is not a state file\n| broken | table\nattempt: ???\n")
        with open(os.path.join(self.tmp, ".the-factory", "checkout-retry", "attempts", "3.md"), "wb") as f:
            f.write(b"\xff\xfe garbage")
        self.srv = server.make_server(self.tmp, 0, rex=server.Rex(runner=FakeRex()))
        self.port = self.srv.server_address[1]
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()

    def tearDown(self):
        self.srv.shutdown()
        self.srv.server_close()
        shutil.rmtree(self.tmp)

    def test_malformed_topic_reports_errors(self):
        code, s = HttpTests.req(self, "GET", "/api/state")
        self.assertEqual(code, 200)
        sf = next(t for t in s["topics"] if t["name"] == "search-facets")
        self.assertIsNone(sf["phase"])
        self.assertTrue(sf["errors"])
        self.assertEqual(sf["tasks"], [])
        self.assertEqual([a["n"] for a in sf["attempts"]], [2, 1])
        cr = next(t for t in s["topics"] if t["name"] == "checkout-retry")
        self.assertEqual(cr["attempts"][0]["n"], 3)
        self.assertIsNone(cr["attempts"][0]["decision"])


class StalledTests(unittest.TestCase):
    """Quiet panes and topics with no recorded progress show up under Waiting on you."""

    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp)
        shutil.copytree(os.path.join(HOME, ".the-factory"), os.path.join(self.tmp, ".the-factory"))
        self.fake = FakeRex()
        self.rex = server.Rex(runner=self.fake, ttl=0)
        self.t0 = max(server.last_activity(os.path.join(self.tmp, ".the-factory", n))
                      for n in ("search-facets", "checkout-retry", "admin-audit-log"))

    def stalled(self, state):
        return [w for w in state["waiting"] if w["kind"] == "stalled"]

    def topic(self, state, name="search-facets"):
        return next(t for t in state["topics"] if t["name"] == name)

    def test_pane_with_unchanged_screen_becomes_quiet(self):
        first = server.build_state(self.tmp, self.rex, now=self.t0)
        self.assertEqual(self.topic(first)["panes"][0]["state"], "working")
        later = server.build_state(self.tmp, self.rex, now=self.t0 + server.PANE_QUIET_S + 1)
        pane = self.topic(later)["panes"][0]
        self.assertEqual((pane["state"], pane["quiet_since"]), ("quiet", server.iso(self.t0)))
        item = next(w for w in self.stalled(later) if w.get("pane_id") == B3)
        self.assertEqual(item["since"], server.iso(self.t0))

    def test_pane_whose_screen_changed_stays_working(self):
        server.build_state(self.tmp, self.rex, now=self.t0)
        self.fake.captures[B3] = WORKING_CAPTURE + "⏺ Bash(pnpm lint)\n"
        later = server.build_state(self.tmp, self.rex, now=self.t0 + server.PANE_QUIET_S + 1)
        self.assertEqual(self.topic(later)["panes"][0]["state"], "working")
        self.assertEqual(self.stalled(later), [])

    def test_topic_in_an_active_phase_with_no_progress_is_stalled(self):
        self.fake.available = False  # no live pane is producing output
        limit = 30 * 60
        fresh = server.build_state(self.tmp, self.rex, now=self.t0 + limit - 5)
        self.assertEqual(self.stalled(fresh), [])
        late = server.build_state(self.tmp, self.rex, now=self.t0 + limit + 5)
        self.assertEqual([(w["topic"], w["command"]) for w in self.stalled(late)],
                         [("search-facets", "/the-factory:run search-facets")])
        # checkout-retry waits on the human and admin-audit-log is in interview: neither is the orchestrator's move
        self.assertNotIn("stalled_since", self.topic(late, "checkout-retry"))
        self.assertNotIn("stalled_since", self.topic(late, "admin-audit-log"))

    def test_a_work_file_written_later_counts_as_progress(self):
        self.fake.available = False
        work = os.path.join(self.tmp, ".the-factory", "search-facets", "work")
        os.makedirs(work, exist_ok=True)
        path = os.path.join(work, "v1-verifier.md")
        with open(path, "w") as f:
            f.write("STATUS: RUNNING\n")
        os.utime(path, (self.t0 + 1790, self.t0 + 1790))
        state = server.build_state(self.tmp, self.rex, now=self.t0 + 30 * 60 + 5)
        self.assertEqual(self.stalled(state), [])


class CheckTests(unittest.TestCase):
    """The dashboard reads scripts/check.py and the verifier's work file; it decides nothing itself."""

    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp)
        shutil.copytree(os.path.join(HOME, ".the-factory"), os.path.join(self.tmp, ".the-factory"))
        self.rex = server.Rex(runner=FakeRex(available=False), ttl=0)
        self.addCleanup(setattr, server, "report_check", server.report_check)
        server.report_check = server.ReportCheck(ttl=0)

    def topic(self, name):
        state = server.build_state(self.tmp, self.rex)
        return state, next(t for t in state["topics"] if t["name"] == name)

    def test_report_that_fails_the_gate_is_flagged_on_the_decision(self):
        state, topic = self.topic("checkout-retry")  # the fixture has no repositories and no verifier file
        self.assertFalse(topic["check"]["ok"])
        self.assertTrue(any("verifier" in p for p in topic["check"]["problems"]))
        decision = next(w for w in state["waiting"] if w["kind"] == "decision")
        self.assertEqual(decision["check_failed"], len(topic["check"]["problems"]))

    def test_report_that_passes_the_gate_is_not_flagged(self):
        real = server.factory_check.problems
        self.addCleanup(setattr, server.factory_check, "problems", real)
        server.factory_check.problems = lambda home, topic, gate: []
        state, topic = self.topic("checkout-retry")
        self.assertEqual(topic["check"], {"gate": "report", "ok": True, "problems": []})
        self.assertNotIn("check_failed", next(w for w in state["waiting"] if w["kind"] == "decision"))

    def test_only_a_topic_awaiting_the_human_is_checked(self):
        _, topic = self.topic("search-facets")
        self.assertNotIn("check", topic)

    def test_verify_progress_is_read_from_the_work_file(self):
        tdir = os.path.join(self.tmp, ".the-factory", "search-facets")
        with open(os.path.join(tdir, "STATE.md")) as f:
            text = f.read()
        with open(os.path.join(tdir, "STATE.md"), "w") as f:
            f.write(text.replace("phase: build", "phase: verify"))
        os.makedirs(os.path.join(tdir, "work"), exist_ok=True)
        with open(os.path.join(tdir, "work", "v1-verifier.md"), "w") as f:
            f.write("STATUS: RUNNING\n## Acceptance criteria\n| AC | repo | verdict | evidence |\n| --- | --- | --- | --- |\n"
                    "| R1-AC1 | web | PASS | `pnpm test a \\| tail -1` -> ok |\n| R1-AC2 | web | FAIL | expected 3, got 2 |\n"
                    "| R2-AC1 | api | UNVERIFIED | needs sandbox key |\n| R2-AC2 | api | UNVERIFIED (not reached) | |\n")
        _, topic = self.topic("search-facets")
        got = {k: topic["verify"][k] for k in ("status", "total", "pass", "fail", "unverified", "not_reached")}
        self.assertEqual(got, {"status": "RUNNING", "total": 4, "pass": 1, "fail": 1, "unverified": 1, "not_reached": 1})


if __name__ == "__main__":
    unittest.main()


class ScreenTests(unittest.TestCase):
    """What a pane's screen says, for the line under a running task."""

    def lines(self, capture):
        return [l.rstrip() for l in capture.splitlines() if l.strip()]

    def test_activity_is_the_newest_tool_call_not_its_output_or_the_spinner(self):
        self.assertEqual(server.activity_line(self.lines(WORKING_CAPTURE)), "Bash(pnpm test facets)")

    def test_activity_without_a_tool_call_skips_borders_menu_options_and_the_status_bar(self):
        self.assertEqual(server.activity_line(self.lines(QUESTION_CAPTURE)), "How long should audit entries be kept?")
        self.assertIsNone(server.activity_line(["╭────╮", "│ ❯  │", "╰────╯", "  ? for shortcuts"]))

    def test_tail_drops_the_box_and_keeps_the_last_lines(self):
        tail = server.screen_tail(self.lines(PERMISSION_CAPTURE), 3)
        self.assertEqual(tail[0], "❯ 1. Yes")
        self.assertTrue(all("│" not in l and "╰" not in l for l in tail))

    def test_a_pane_that_asks_shows_its_question_and_since_when(self):
        rex = server.Rex(runner=FakeRex())
        first = server.build_state(HOME, rex, now=1000.0)
        later = server.build_state(HOME, rex, now=1300.0)
        ask = next(w for w in later["waiting"] if w["kind"] == "permission")
        self.assertEqual((ask["detail"], ask["task"]), ("Do you want to proceed?", "t4"))
        self.assertEqual(ask["since"], next(w for w in first["waiting"] if w["kind"] == "permission")["since"])
        self.assertIn("Do you want to proceed?", ask["tail"])
        t4 = next(t for t in find(later, "search-facets")["tasks"] if t["id"] == "t4")
        self.assertEqual((t4["pane"]["state"], t4["pane"]["activity"]), ("permission", "Do you want to proceed?"))


def find(state, name):
    return next(t for t in state["topics"] if t["name"] == name)


class OverviewTests(unittest.TestCase):
    def setUp(self):
        self.state = server.build_state(HOME, server.Rex(runner=FakeRex()))

    def test_a_decision_waits_since_its_report_was_written(self):
        dec = next(w for w in self.state["waiting"] if w["kind"] == "decision")
        self.assertEqual((dec["since"], dec["not_verified"]), ("2026-12-14T13:20:05Z", 1))
        self.assertEqual(find(self.state, "checkout-retry")["attempts"][0]["human_checks"], 2)

    def test_a_dropped_topic_waits_on_nobody(self):
        """Its task table and panes still say blocked, running or asking; the human gave it up, so none of it counts."""
        tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, tmp, True)
        shutil.copytree(os.path.join(HOME, ".the-factory"), os.path.join(tmp, ".the-factory"))
        waiting = {w["topic"] for w in self.state["waiting"]}
        self.assertEqual(waiting, {"search-facets", "checkout-retry", "admin-audit-log"})
        for name in waiting:
            path = os.path.join(tmp, ".the-factory", name, "STATE.md")
            with open(path, encoding="utf-8") as f:
                text = f.read()
            with open(path, "w", encoding="utf-8") as f:
                f.write(re.sub(r"(?m)^phase: .*$", "phase: dropped", text, count=1))
        state = server.build_state(tmp, server.Rex(runner=FakeRex()))
        self.assertEqual(state["waiting"], [])
        self.assertEqual({t["phase"] for t in state["topics"]}, {"dropped", "shipped"})
        self.assertEqual([t.get("errors") for t in state["topics"]], [None] * 4)

    def test_budget_comes_from_the_project_limits(self):
        self.assertEqual((self.state["budget_usd"], find(self.state, "search-facets")["budget_usd"]), (10.0, 10.0))
        self.assertIsNone(server.parse_project("topic-budget-usd: none\n")["topic_budget_usd"])
        self.assertEqual(server.parse_project("topic-budget-usd: $7.50\n")["topic_budget_usd"], 7.5)

    def test_lanes_are_the_recorded_runs_and_the_waits_between_report_and_decision(self):
        lanes = find(self.state, "search-facets")["lanes"]
        self.assertEqual(len(lanes["runs"]), 9)
        self.assertEqual(lanes["waits"], [{"start": "2026-12-14T10:15:00Z", "end": "2026-12-14T10:40:22Z"},
                                          {"start": "2026-12-14T11:55:00Z", "end": "2026-12-14T12:20:14Z"}])
        self.assertNotIn("lanes", find(self.state, "admin-audit-log"))

    def test_requirements_of_the_spec_are_listed(self):
        self.assertEqual(find(self.state, "checkout-retry")["requirements"][0], {"id": "R1", "title": "Retry endpoint", "acs": 3})


class NewFormatTests(unittest.TestCase):
    """A topic of the new format (`format: 2`, events.jsonl), made with ledger.py commands."""

    LEDGER = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "scripts", "ledger.py")
    PROJECT = ("# Project profile\n\n## Repos\n\n"
               "| repo | path | default-branch | format | lint | test | build | test-paths |\n"
               "| --- | --- | --- | --- | --- | --- | --- | --- |\n"
               "| api | api | main | UNKNOWN | UNKNOWN | make test | UNKNOWN | test/** |\n")

    def setUp(self):
        self.home = os.path.realpath(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.home)
        self.tdir = os.path.join(self.home, ".the-factory", "new")
        os.makedirs(os.path.join(self.home, ".the-factory"))
        self.put(os.path.join(self.home, ".the-factory", "PROJECT.md"), self.PROJECT)
        self.ledger("init")

    def put(self, path, text):
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w") as f:
            f.write(text)

    def git(self, *args):
        return subprocess.run(["git", "-C", os.path.join(self.home, "api"), "-c", "user.name=t",
                               "-c", "user.email=t@example.invalid", *args],
                              capture_output=True, text=True, check=True).stdout.strip()

    def commit(self, name):
        self.put(os.path.join(self.home, "api", name), name)
        self.git("add", "--", name)
        self.git("commit", "-q", "-m", name)
        return self.git("rev-parse", "HEAD")

    def done_task(self, card):
        """A merged task: a real repository, a commit inside `owns`, a passed gate."""
        os.makedirs(os.path.join(self.home, "api"))
        self.git("init", "-q", "-b", "main")
        base = self.commit("a.txt")
        self.git("switch", "-q", "-c", "factory/new")
        self.put(os.path.join(self.tdir, "spec.md"),
                 "# Spec: new\n\nstatus: confirmed\n\n## Goal\n\nG.\n\n## Requirements\n\n### R1 First\n\n"
                 "- R1-AC1: one \u2014 verify (api): `make test` -> ok\n\n## Open questions\n")
        self.ledger("repo", "api", "--branch", "factory/new", "--base", base)
        self.task(card)
        self.ledger("start", card)
        head = self.commit(f"src/{card}/code.py")
        self.run_returns(card, "DONE")
        self.ledger("gate", card, "--since", base)
        self.ledger("merge", card, "--commit", head)

    def ledger(self, command, *args):
        done = subprocess.run([sys.executable, "-B", self.LEDGER, command, self.home, "new", *args],
                              capture_output=True, text=True, timeout=30)
        self.assertEqual(done.returncode, 0, f"{command} {args}: {done.stdout}{done.stderr}")

    def task(self, card, *extra):
        self.ledger("task", card, "--repo", "api", "--reqs", "R1", "--role", "implementer",
                    "--owns", f"src/{card}", *extra)

    def blocked_run(self, card):
        self.ledger("start", card)
        self.run_returns(card, "BLOCKED")

    def run_returns(self, card, status):
        path = os.path.join(self.tdir, "work", f"{card}-implementer.md")
        self.put(path, f"STATUS: {status}\n")
        self.ledger("return", card, "--work", path)

    def tasks(self):
        topic = find(server.build_state(self.home, server.Rex(FakeRex(available=False))), "new")
        self.assertNotIn("errors", topic)
        return {t["id"]: t for t in topic["tasks"]}

    def events(self, card, name):
        with open(os.path.join(self.tdir, "events.jsonl")) as f:
            found = [json.loads(line) for line in f]
        return [e for e in found if e["card"] == card and e["event"] == name]

    def test_r9_ac3_eight_states_are_given_as_the_old_status_and_as_state(self):
        self.done_task("T8")
        self.task("T1")
        self.task("T2", "--after", "T1")
        for card in ("T3", "T4", "T5", "T6", "T7"):
            self.task(card)
        self.ledger("start", "T3")
        self.blocked_run("T4")
        self.ledger("ask", "T5", "--kind", "question", "--text", "which")
        for n in range(3):
            if n:
                self.ledger("retry", "T6", "--reason", "again")
            self.blocked_run("T6")
        self.ledger("retire", "T7", "--reason", "replanned")
        got = {i: (t["state"], t["status"]) for i, t in self.tasks().items()}
        self.assertEqual(got, {
            "T1": ("ready", "todo"), "T2": ("waiting", "todo"), "T3": ("running", "running"),
            "T4": ("problem", "running"), "T5": ("needs-human", "blocked"), "T6": ("failed", "blocked"),
            "T7": ("retired", "retired"), "T8": ("done", "done")})

    def test_r9_ac5_start_time_is_the_first_started_event(self):
        self.task("T1")
        self.task("T2")
        self.blocked_run("T1")
        self.ledger("retry", "T1", "--reason", "again")
        self.ledger("start", "T1")
        first, second = self.events("T1", "started")
        self.assertNotEqual(first["time"], second["time"])
        tasks = self.tasks()
        self.assertEqual(tasks["T1"]["started_at"], first["time"])
        self.assertIsNone(tasks["T2"]["started_at"])

    def test_r9_ac5_fix_task_is_named_by_its_created_title(self):
        self.task("T1")
        self.task("T9", "--origin", "T1", "--title", "Count the empty brand once")
        self.assertEqual(self.tasks()["T9"]["title"], "Count the empty brand once")

    def test_r9_ac6_events_file_counts_as_activity_and_is_watched(self):
        events = os.path.join(self.tdir, "events.jsonl")
        for root, _, names in os.walk(self.tdir):
            for name in names:
                os.utime(os.path.join(root, name), (1_000_000, 1_000_000))
        os.utime(events, (2_000_000, 2_000_000))
        self.assertEqual(server.last_activity(self.tdir), 2_000_000)
        sig = server.watch_signature(self.home)
        self.assertIn(events, [p for p, _, _ in sig])
        os.utime(events, (3_000_000, 3_000_000))
        self.assertNotEqual(server.watch_signature(self.home), sig)


class ChangesTests(unittest.TestCase):
    """The files a topic changed, read from scratch git repositories."""

    @classmethod
    def setUpClass(cls):
        sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "tests"))
        import repos
        cls.tmp = tempfile.mkdtemp()
        cls.home = os.path.join(cls.tmp, "home")
        shutil.copytree(HOME, cls.home)
        cls.heads = repos.build(cls.home)
        cls.factory = os.path.join(cls.home, ".the-factory")
        cls.git = staticmethod(repos.git)
        cls.commit = staticmethod(repos.commit)

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp)

    def files(self, changes, repo):
        return {f["path"]: f for f in next(r for r in changes["repos"] if r["repo"] == repo)["files"]}

    def test_files_of_the_topic_branch_carry_their_counts_and_the_task_that_owns_them(self):
        c = server.topic_changes(self.home, self.factory, "checkout-retry")
        api = self.files(c, "api")
        self.assertEqual(c["problems"], [])
        self.assertEqual({p: f["task"] for p, f in api.items()}, {
            "api/README.md": None, "api/src/payments/idempotency.ts": "t2",
            "api/src/payments/retry.ts": "t1", "api/test/payments/retry.test.ts": "t4"})
        self.assertEqual({f["task"] for f in self.files(c, "web").values()}, {"t3"})
        self.assertGreater(api["api/src/payments/retry.ts"]["added"], 40)
        self.assertEqual([t["id"] for t in c["tasks"]], ["t1", "t2", "t3", "t4"])

    def test_an_attempt_is_read_at_the_commit_its_report_names_and_marks_where_to_look_first(self):
        one = self.files(server.topic_changes(self.home, self.factory, "checkout-retry", 1), "api")
        two = server.topic_changes(self.home, self.factory, "checkout-retry", 2)
        self.assertNotIn("api/README.md", one)  # the README was changed after attempt 1
        self.assertEqual(next(r for r in two["repos"] if r["repo"] == "api")["sha"], self.heads[("checkout-retry", 2)]["api"][:12])
        marks = {p: f.get("look") for p, f in self.files(two, "api").items() if f.get("look")}
        self.assertEqual(marks, {"api/src/payments/retry.ts": 42, "api/src/payments/idempotency.ts": 18})

    def test_one_file_diff_is_what_git_prints(self):
        text, cut = server.file_diff(self.home, self.factory, "search-facets", "api", "api/src/search/index.ts")
        self.assertFalse(cut)
        self.assertIn("+  await index.reindex([e.productId]);", text)
        self.assertIn("-  await index.rebuild();", text)

    def test_what_the_base_branch_did_meanwhile_is_not_part_of_the_change(self):
        api = os.path.join(self.home, "api")
        self.commit(api, "unrelated work on main", {"api/CHANGELOG.md": "later\n"})
        try:
            c = server.topic_changes(self.home, self.factory, "search-facets")
            self.assertNotIn("api/CHANGELOG.md", self.files(c, "api"))
        finally:
            self.git(api, "reset", "-q", "--hard", "HEAD~1")

    def test_a_path_that_is_an_option_or_leaves_the_repository_is_refused(self):
        for bad in ("../web/x", "--output=/tmp/x", "/etc/passwd", "a/../../b", ""):
            self.assertEqual(server.file_diff(self.home, self.factory, "search-facets", "api", bad)[0], None, bad)
        self.assertIsNone(server.file_diff(self.home, self.factory, "search-facets", "nope", "x")[0])
        for bad in ("--all", "a..b", "-x", "", "x y"):
            self.assertFalse(server.is_rev(bad), bad)

    def test_a_branch_git_does_not_have_is_a_problem_not_an_error(self):
        c = server.topic_changes(self.home, self.factory, "rate-limit-v2", 1)
        self.assertEqual(c["repos"], [])
        self.assertIn("api: git does not know", c["problems"][0])

    def test_numstat_reads_renames_and_binary_files(self):
        rows = server.numstat("3\t1\tsrc/a.ts\n-\t-\timg/logo.png\n0\t0\tsrc/{old => new}/b.ts\n2\t2\told.md => new.md\n")
        self.assertEqual(rows, [{"path": "src/a.ts", "added": 3, "deleted": 1}, {"path": "img/logo.png", "added": None, "deleted": None},
                                {"path": "src/new/b.ts", "added": 0, "deleted": 0}, {"path": "new.md", "added": 2, "deleted": 2}])

    def test_changes_and_diffs_are_served_and_bad_requests_are_404(self):
        srv = server.make_server(self.home, 0, rex=server.Rex(runner=FakeRex()))
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        try:
            def get(path):
                c = http.client.HTTPConnection("127.0.0.1", srv.server_address[1], timeout=10)
                c.request("GET", path)
                r = c.getresponse()
                body = json.loads(r.read())
                c.close()
                return r.status, body
            code, body = get("/api/topics/checkout-retry/changes?attempt=2")
            self.assertEqual((code, len(body["repos"]), body["attempt"]), (200, 2, 2))
            code, body = get("/api/topics/checkout-retry/diff?attempt=2&repo=web&path=web/src/checkout/useRetry.ts")
            self.assertEqual(code, 200)
            self.assertIn("+export function useRetry", body["diff"])
            self.assertEqual(get("/api/topics/checkout-retry/diff?repo=web&path=../../etc/passwd")[0], 404)
            self.assertEqual(get("/api/topics/checkout-retry/changes?attempt=9")[0], 404)
            self.assertEqual(get("/api/topics/checkout-retry/changes?attempt=2;rm")[0], 404)
            self.assertEqual(get("/api/topics/nope/changes")[0], 404)
        finally:
            srv.shutdown()
            srv.server_close()

    def test_the_sample_in_ui_mock_is_what_the_server_reads_from_these_repositories(self):
        mock = os.path.join(os.path.dirname(os.path.abspath(__file__)), "ui", "mock")
        with open(os.path.join(mock, "changes-checkout-retry-2.json"), encoding="utf-8") as f:
            sample = json.load(f)
        self.assertEqual(sample, server.topic_changes(self.home, self.factory, "checkout-retry", 2))
