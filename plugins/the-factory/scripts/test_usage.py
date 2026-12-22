"""Tests for usage.py. Each test builds a scratch factory home and a stand-in for ~/.claude/projects.

Run: python3 -m unittest discover -s scripts -p 'test_*.py'
"""
import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
from datetime import datetime, timezone
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
SCRIPT = os.path.join(HERE, "usage.py")
sys.path.insert(0, HERE)
import usage  # noqa: E402

SESSION = "11111111-2222-3333-4444-555555555555"


def ts(t):
    return datetime.fromtimestamp(t, timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z"


def reply(t, rid, model="claude-opus-5-5", **u):
    usage_ = {"input_tokens": u.get("i", 0), "cache_read_input_tokens": u.get("r", 0),
              "output_tokens": u.get("o", 0), "cache_creation_input_tokens": u.get("w5", 0) + u.get("w1", 0),
              "cache_creation": {"ephemeral_5m_input_tokens": u.get("w5", 0),
                                 "ephemeral_1h_input_tokens": u.get("w1", 0)}}
    if u.get("speed"):
        usage_["speed"] = u["speed"]
    if u.get("searches"):
        usage_["server_tool_use"] = {"web_search_requests": u["searches"]}
    return {"type": "assistant", "timestamp": ts(t), "message": {"id": rid, "model": model, "usage": usage_}}


def prompt(t, text):
    return {"type": "user", "timestamp": ts(t), "message": {"role": "user", "content": text}}


def write_jsonl(path, items):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "a", encoding="utf-8") as f:
        for d in items:
            f.write(json.dumps(d) + "\n")


PAGE = """# Pricing

| Model | Input | Output |
| :---- | :---- | :---- |
| Claude Opus 7 | $90 / MTok | $90 / MTok |

%s
| :---- | :---- | :---- | :---- | :---- | :---- |
| Claude Opus 7 | $6 / MTok | $7.50 / MTok | $12 / MTok | $0.30 / MTok<sup>2</sup> | $30 / MTok |
| Claude Fable 6.1 ([limited (x)](https://example.com/a)) | $8 / MTok | $10 / MTok | $16 / MTok | $0.20 / MTok | $40 / MTok |
| Claude Haiku 7 (for prompts up to 100,000 tokens) | $1 / MTok | $1 / MTok | $1 / MTok | $1 / MTok | $1 / MTok |
| Claude Haiku 7 (for prompts over 100,000 tokens) | $2 / MTok | $2 / MTok | $2 / MTok | $2 / MTok | $2 / MTok |
| Claude Sonnet 7 | contact us | $1 / MTok | $1 / MTok | $1 / MTok | $1 / MTok |

| Claude Opus 8 | $1 / MTok | $1 / MTok | $1 / MTok | $1 / MTok | $1 / MTok |
""" % usage.PRICES_HEADER


class NoNetwork(unittest.TestCase):
    """An empty price cache, and a pricing page that cannot be reached until a test sets `self.fetch`."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.cache = tmp.name
        for p in (mock.patch.dict(os.environ, XDG_CACHE_HOME=self.cache), mock.patch.object(usage, "_looked_up", None)):
            p.start()
            self.addCleanup(p.stop)
        p = mock.patch.object(usage, "fetch_prices", side_effect=OSError("offline"))
        self.fetch = p.start()
        self.addCleanup(p.stop)


class Lookup(NoNetwork):
    def test_page_gives_one_price_models_only(self):
        self.assertEqual(usage.parse_prices(PAGE), {"claude-opus-7": [6, 7.5, 12, 0.3, 30],
                                                    "claude-fable-6-1": [8, 10, 16, 0.2, 40]})

    def test_page_with_other_columns_gives_nothing(self):
        self.assertEqual(usage.parse_prices(PAGE.replace("5m cache writes | 1h", "1h cache writes | 5m")), {})

    def test_new_model_is_priced_from_the_page_once_and_then_from_the_cache(self):
        self.fetch.side_effect = lambda: usage.parse_prices(PAGE)
        u = reply(0, "a", i=1_000_000)["message"]["usage"]
        self.assertAlmostEqual(usage.reply_cost("claude-opus-7-20270101", u), 6)
        usage._looked_up = None  # a later process
        with mock.patch.object(usage.time, "time", return_value=time.time() + 10 * usage.LOOKUP_RETRY):
            self.assertAlmostEqual(usage.reply_cost("claude-opus-7", u), 6)
        self.assertEqual(self.fetch.call_count, 1)

    def test_failed_lookup_leaves_no_price_and_waits_before_the_next(self):
        self.assertIsNone(usage.price_of("claude-opus-7"))
        usage._looked_up = None
        self.assertIsNone(usage.price_of("claude-opus-7"))
        self.assertEqual(self.fetch.call_count, 1)
        self.fetch.side_effect = lambda: usage.parse_prices(PAGE)
        with mock.patch.object(usage.time, "time", return_value=time.time() + usage.LOOKUP_RETRY + 1):
            self.assertEqual(usage.price_of("claude-opus-7")[0], 6)

    def test_known_and_foreign_models_never_reach_the_page(self):
        self.assertEqual(usage.price_of("claude-opus-5-6"), usage.PRICES["claude-opus-5-6"])
        self.assertIsNone(usage.price_of("my-private-model"))
        self.fetch.assert_not_called()

    def test_broken_cache_is_read_as_empty(self):
        os.makedirs(os.path.dirname(usage.cache_path()))
        for text in ("{", "[]", '{"tried": 0, "models": {"claude-opus-7": ["x", 1, 1, 1, 1]}}'):
            with open(usage.cache_path(), "w") as f:
                f.write(text)
            usage._looked_up = None
            self.assertIsNone(usage.price_of("claude-opus-7"))

    def test_unwritable_cache_does_not_stop_the_lookup(self):
        self.fetch.side_effect = lambda: usage.parse_prices(PAGE)
        with mock.patch.dict(os.environ, XDG_CACHE_HOME=os.path.abspath(__file__)):
            self.assertEqual(usage.price_of("claude-opus-7")[0], 6)

    def test_fast_replies_of_a_looked_up_model_stay_unpriced(self):
        self.fetch.side_effect = lambda: usage.parse_prices(PAGE)
        self.assertIsNone(usage.reply_cost("claude-opus-7", reply(0, "a", i=1, speed="fast")["message"]["usage"]))

    def test_run_names_the_models_priced_from_the_page(self):
        self.fetch.side_effect = lambda: usage.parse_prices(PAGE)
        path = os.path.join(self.cache, "s.jsonl")
        write_jsonl(path, [reply(1, "a", model="claude-opus-7", o=1_000_000), reply(2, "b", o=1_000_000)])
        m = usage.measure(path)
        self.assertAlmostEqual(m["cost_usd"], 50)
        self.assertEqual(m["fetched_prices"], {"claude-opus-7": [6, 7.5, 12, 0.3, 30]})
        self.assertEqual(usage.summarize([dict(m, kind="run")])["fetched_prices"], ["claude-opus-7"])


class Pricing(NoNetwork):
    def test_every_token_kind_has_its_own_price(self):
        # Opus 5.5: $4 in, $5 5m write, $8 1h write, $0.20 read, $20 out per million.
        u = reply(0, "a", i=1000, w5=2000, w1=3000, r=10000, o=500)["message"]["usage"]
        self.assertAlmostEqual(usage.reply_cost("claude-opus-5-5", u), 0.05)

    def test_dated_and_context_suffixes_name_the_same_model(self):
        u = reply(0, "a", i=1_000_000)["message"]["usage"]
        self.assertAlmostEqual(usage.reply_cost("claude-sonnet-4-5-20250929", u), 3.0)
        self.assertAlmostEqual(usage.reply_cost("claude-opus-5-5[1m]", u), 4.0)

    def test_unknown_model_has_no_price(self):
        self.assertIsNone(usage.reply_cost("claude-unknown-9", reply(0, "a", i=10)["message"]["usage"]))

    def test_haiku_55_long_prompt_and_fast_mode_and_web_search(self):
        long_ = reply(0, "a", i=1000, r=100_000, o=1000)["message"]["usage"]
        self.assertAlmostEqual(usage.reply_cost("claude-haiku-5-5", long_), (1000 * 0.5 + 100_000 * 0.05 + 1000 * 2.5) / 1e6)
        fast = reply(0, "a", i=1_000_000, o=1_000_000, speed="fast")["message"]["usage"]
        self.assertAlmostEqual(usage.reply_cost("claude-opus-5-5", fast), 8 + 40)
        self.assertIsNone(usage.reply_cost("claude-sonnet-5-5", fast))
        search = reply(0, "a", searches=3)["message"]["usage"]
        self.assertAlmostEqual(usage.reply_cost("claude-opus-5-5", search), 0.03)

    def test_cache_writes_without_a_split_count_as_five_minute_writes(self):
        u = {"input_tokens": 0, "output_tokens": 0, "cache_creation_input_tokens": 1_000_000}
        self.assertAlmostEqual(usage.reply_cost("claude-opus-5-5", u), 5.0)


class Measure(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = os.path.join(tmp.name, "s.jsonl")

    def test_a_reply_repeated_per_content_block_counts_once(self):
        write_jsonl(self.path, [prompt(100, "go"), reply(110, "m1", i=10, o=100), reply(110, "m1", i=10, o=100),
                                reply(111, "m1", i=10, o=100), reply(150, "m2", i=5, o=50)])
        m = usage.measure(self.path)
        self.assertEqual(m["replies"], 2)
        self.assertEqual(m["tokens"]["output"], 150)
        self.assertEqual(m["seconds"], 50)
        self.assertAlmostEqual(m["cost_usd"], (15 * 4 + 150 * 20) / 1e6)

    def test_synthetic_replies_are_skipped_and_unknown_models_are_counted_but_unpriced(self):
        write_jsonl(self.path, [reply(1, "a", model="<synthetic>", o=9), reply(2, "b", i=1_000_000),
                                reply(3, "c", model="other-model", o=7)])
        m = usage.measure(self.path)
        self.assertEqual((m["replies"], m["unpriced_replies"], m["tokens"]["output"]), (2, 1, 7))
        self.assertAlmostEqual(m["cost_usd"], 4.0)
        self.assertEqual(m["models"], {"claude-opus-5-5": 1, "other-model": 1})

    def test_only_unpriced_replies_leave_the_cost_empty(self):
        write_jsonl(self.path, [reply(1, "a", model="other-model", o=7)])
        self.assertIsNone(usage.measure(self.path)["cost_usd"])

    def test_claude_codes_total_counts_only_when_no_reply_follows_it(self):
        write_jsonl(self.path, [reply(1, "a", o=10), {"type": "cost-state", "totalCostUSD": 1.5}])
        self.assertEqual(usage.measure(self.path)["reported_cost_usd"], 1.5)
        write_jsonl(self.path, [reply(2, "b", o=10)])
        self.assertIsNone(usage.measure(self.path)["reported_cost_usd"])

    def test_window_takes_replies_that_began_after_it_opened_and_says_where_the_next_begins(self):
        write_jsonl(self.path, [reply(10, "a", o=1), reply(20, "b", o=2), reply(30, "c", o=4), reply(31, "b", o=2)])
        m = usage.measure(self.path, since=10)
        self.assertEqual((m["replies"], m["tokens"]["output"]), (2, 6))
        self.assertEqual(m["last_reply"], ts(30))
        # "b" began at 20: its later copy at 31 does not bring it into a window that opens at 25.
        self.assertEqual(usage.measure(self.path, since=25)["replies"], 1)


class Commands(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = os.path.join(tmp.name, "home")
        self.projects = os.path.join(tmp.name, "projects")
        os.makedirs(os.path.join(self.home, ".the-factory", "t", "work"))
        with open(os.path.join(self.home, ".the-factory", "t", "STATE.md"), "w") as f:
            f.write("# STATE: t\n\nphase: build\nattempt: 2\n")
        self.main = os.path.join(self.projects, "-repo", SESSION + ".jsonl")
        write_jsonl(self.main, [prompt(1, "hi")])
        self.work = os.path.join(self.home, ".the-factory", "t", "work", "T1-implementer.md")

    def run_it(self, *args, env_session=SESSION):
        env = dict(os.environ, CLAUDE_CODE_SESSION_ID=env_session)
        out = subprocess.run([sys.executable, "-B", SCRIPT, args[0], self.home, "t", "--projects", self.projects,
                              *args[1:]], capture_output=True, text=True, env=env, timeout=20)
        return out.returncode, (out.stdout + out.stderr).strip()

    def rows(self):
        return usage.read_rows(usage.usage_path(self.home, "t"))

    def subagent(self, name, role, work, items):
        base = os.path.join(self.projects, "-repo", SESSION, "subagents", name)
        start = usage.parse_time(items[0]["timestamp"]) - 1
        write_jsonl(base + ".jsonl", [prompt(start, "brief\nWork file: " + work)] + items)
        with open(base + ".meta.json", "w") as f:
            json.dump({"agentType": "the-factory:" + role}, f)

    def test_pane_run_uses_the_session_noted_at_its_start(self):
        pane = "99999999-0000-0000-0000-000000000001"
        self.assertEqual(self.run_it("open", "--task", "T1", "--role", "implementer", "--session", pane)[0], 0)
        self.assertEqual(usage.summarize(self.rows())["running"][0]["task"], "T1")
        write_jsonl(os.path.join(self.projects, "-wt-T1", pane + ".jsonl"),
                    [prompt(100, "Read your brief"), reply(160, "a", i=1_000_000), reply(220, "b", o=1000)])
        code, out = self.run_it("record", "--task", "T1", "--role", "implementer", "--work", self.work)
        self.assertEqual(code, 0, out)
        [row] = self.rows()
        self.assertEqual((row["kind"], row["source"], row["session"], row["attempt"]), ("run", "pane", pane, 2))
        self.assertEqual(row["seconds"], 120)
        self.assertAlmostEqual(row["cost_usd"], 4.02)
        self.assertEqual(row["cost_source"], "estimate")
        self.assertEqual(usage.summarize(self.rows())["running"], [])

    def test_ended_pane_session_takes_claude_codes_own_total(self):
        pane = "99999999-0000-0000-0000-000000000002"
        self.run_it("open", "--task", "T1", "--role", "implementer", "--session", pane)
        write_jsonl(os.path.join(self.projects, "-wt-T1", pane + ".jsonl"),
                    [prompt(100, "go"), reply(110, "a", i=1000), {"type": "cost-state", "totalCostUSD": 0.0123}])
        self.run_it("record", "--task", "T1", "--role", "implementer", "--work", self.work)
        [row] = self.rows()
        self.assertEqual((row["cost_usd"], row["cost_source"]), (0.0123, "claude-code"))

    def test_in_process_run_is_the_newest_unrecorded_subagent_given_that_work_file(self):
        other = self.work.replace("T1", "T2")
        self.subagent("agent-a", "implementer", self.work, [reply(100, "a", o=1000)])
        self.subagent("agent-b", "implementer", other, [reply(100, "b", o=2000)])
        self.subagent("agent-c", "verifier", self.work, [reply(100, "c", o=3000)])
        self.assertEqual(self.run_it("record", "--task", "T1", "--role", "implementer", "--work", self.work)[0], 0)
        self.assertEqual(self.rows()[-1]["tokens"]["output"], 1000)
        # A retry writes the same work file again: the next record takes the newer transcript, not the counted one.
        self.subagent("agent-d", "implementer", self.work, [reply(500, "d", o=4000)])
        self.run_it("record", "--task", "T1", "--role", "implementer", "--work", self.work)
        self.assertEqual([r["tokens"]["output"] for r in self.rows()], [1000, 4000])
        code, out = self.run_it("record", "--task", "T1", "--role", "implementer", "--work", self.work)
        self.assertEqual(code, 1)
        self.assertIn("not recorded", out)
        self.assertEqual(len(self.rows()), 2)

    def test_orchestrator_counts_each_reply_of_its_session_once(self):
        code, out = self.run_it("orchestrator")
        self.assertEqual(code, 0, out)
        self.assertIn("opened", out)
        opened = usage.parse_time(self.rows()[0]["start"])
        write_jsonl(self.main, [reply(opened - 50, "before", o=7), reply(opened + 0.5, "after", o=11)])
        time.sleep(1)
        self.run_it("orchestrator")
        row = self.rows()[-1]
        self.assertEqual((row["source"], row["tokens"]["output"]), ("orchestrator", 11))
        # The reply that ran that call is written to the transcript only after the call: it began before the call
        # did, and still belongs to the next window, once.
        called = usage.parse_time(row["recorded"])
        write_jsonl(self.main, [reply(called - 0.2, "late", o=13), reply(called + 0.3, "late", o=13)])
        self.run_it("orchestrator")
        self.assertEqual(self.rows()[-1]["tokens"]["output"], 13)
        self.run_it("orchestrator")  # nothing new since: an empty window that does not move
        self.assertEqual(self.rows()[-1]["replies"], 0)
        self.assertEqual(sum(r.get("tokens", {}).get("output", 0) for r in self.rows()), 24)

    def test_no_topic_or_no_transcript_is_an_error(self):
        out = subprocess.run([sys.executable, "-B", SCRIPT, "summary", self.home, "nope"], capture_output=True,
                             text=True, timeout=20)
        self.assertEqual(out.returncode, 0)  # summary of nothing is not an error
        self.assertEqual(self.run_it("orchestrator", env_session="no-such-session")[0], 1)


class Summary(unittest.TestCase):
    def test_totals_per_task_role_and_model(self):
        rows = [
            {"kind": "run", "task": "T1", "role": "implementer", "source": "pane", "seconds": 60, "cost_usd": 1.0,
             "replies": 3, "unpriced_replies": 0, "start": "2026-01-01T00:00:00.000Z",
             "end": "2026-01-01T00:01:00.000Z", "tokens": {"input": 1, "cache_write": 2, "cache_read": 3, "output": 4},
             "models": {"claude-opus-5-5": 3}},
            {"kind": "run", "task": "T2", "role": "implementer", "source": "pane", "seconds": 90, "cost_usd": 0.5,
             "replies": 2, "unpriced_replies": 1, "start": "2026-01-01T00:00:30.000Z",
             "end": "2026-01-01T00:02:00.000Z", "tokens": {"input": 1, "cache_write": 0, "cache_read": 0, "output": 1},
             "models": {"claude-sonnet-5-5": 2}},
            {"kind": "run", "task": "-", "role": "orchestrator", "source": "orchestrator", "seconds": 30,
             "cost_usd": None, "replies": 1, "unpriced_replies": 1, "start": "2026-01-01T00:03:00.000Z",
             "end": "2026-01-01T00:03:30.000Z"},
            {"kind": "open", "task": "T3", "role": "verifier", "source": "pane", "start": "2026-01-01T00:04:00.000Z"},
        ]
        s = usage.summarize(rows)
        self.assertEqual((s["total"]["runs"], s["total"]["seconds"], s["total"]["cost_usd"]), (3, 180, 1.5))
        self.assertEqual(s["total"]["unpriced_replies"], 2)
        self.assertEqual(s["wall"]["seconds"], 210)  # first start to last end; less than the 180 + overlap would say
        self.assertEqual(set(s["tasks"]), {"T1", "T2"})
        self.assertEqual(s["roles"]["implementer"]["runs"], 2)
        self.assertIsNone(s["roles"]["orchestrator"]["cost_usd"])
        self.assertEqual(s["models"], {"claude-opus-5-5": 3, "claude-sonnet-5-5": 2})
        self.assertEqual(s["running"], [{"task": "T3", "role": "verifier", "since": "2026-01-01T00:04:00.000Z"}])


if __name__ == "__main__":
    unittest.main()
