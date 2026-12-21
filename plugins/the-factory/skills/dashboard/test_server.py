import http.client
import json
import os
import shutil
import sys
import tempfile
import threading
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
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
