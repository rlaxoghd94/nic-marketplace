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
        self.assertEqual(sorted(names), ["admin-audit-log", "checkout-retry", "search-facets"])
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
        self.assertEqual(len(json.loads(data[6:])["topics"]), 3)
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
