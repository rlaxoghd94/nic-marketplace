"""Temporary repositories, no API calls and no outbound test traffic."""

import contextlib
from concurrent.futures import ThreadPoolExecutor
from io import StringIO
import json
import os
from pathlib import Path
import re
from string import Formatter
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
import health_fixture

health_fixture.guard()

import checks
import discovery
import engine
import graph
import messages
import parallel
import protocol
import render
import storage
from storage import local, locked, read, write


class ProjectCase(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        home = Path(temp.name).resolve()
        top = home / "demo"
        self.put(home / ".the-factory/PROJECT.md", "language: ko\n")
        top.mkdir()
        subprocess.check_call(["git", "init", "-q", str(top)])
        self.enterContext(storage.target(*storage.locate(top)))
        self.addCleanup(patch.stopall)
        self.tools = patch("engine.checks.collect", return_value=[]).start()
        self.put("pyproject.toml", '[project]\nname = "demo"\n')
        self.put("lib/value.py", 'def read(): return "hello"\n')
        self.put("app/entry.py", "from lib.value import read\nprint(read())\n")
        self.put("docs/copy.py", "1/0")
        self.put("dist/out.py", "1/0")

    @staticmethod
    def put(name, text):
        Path(name).parent.mkdir(parents=True, exist_ok=True)
        Path(name).write_text(text)

    @staticmethod
    def git(*args):
        return subprocess.check_output(["git", *args], text=True)

    @staticmethod
    def plan():
        with locked(True):
            return engine.plan()

    def start(self):
        planned = self.plan()
        if planned["status"] == "planned":
            engine.start(read("state.json"), planned["run"])
        return planned

    @staticmethod
    def advance(slots=2, sample=(0.2, 50)):
        state = read("state.json")
        return engine.advance(state, slots=slots, sample=sample)

    def prepare(self, task, summary=None, issue=False, decision="confirm"):
        state = read("state.json")
        built = engine.load_graph(state)
        with contextlib.redirect_stdout(StringIO()):
            protocol.show(state, built, task)
        body = protocol.packet(state, built, task)
        data = {"receipt": body["receipt"]}
        if body["mode"] == "challenge":
            data["verdicts"] = {i["id"]: {"decision": decision, "reason": "반례 대조"} for i in body["candidates"]}
        else:
            data.update(
                overview="요약",
                summary=summary or {"call": "same"},
                checks={d: {"status": "verified", "reason": "검증 완료"} for d in body["imports"]},
                issues=[],
            )
            if issue:
                data["issues"].append(
                    {
                        "path": body["source"][0]["path"],
                        "line": 1,
                        "symbol": "call",
                        "rule": "lost-result",
                        "severity": "high",
                        "title": "문제 </summary><script>boom()</script>",
                        "impact": "실패",
                        "test": "확인",
                        "fix": "전파",
                        "evidence": "근거",
                        "dep": None,
                    }
                )
        return state, built, body, data

    def complete(self, summaries=None, issue_in=None, decision="confirm"):
        tasks = []
        for _ in range(30):
            result = self.advance()
            if result["status"] == "complete":
                return tasks
            for j in result["tasks"]:
                tasks.append((j["area"], j["mode"]))
                state, built, body, data = self.prepare(
                    j["task"], (summaries or {}).get(j["area"]), j["area"] == issue_in, decision
                )
                protocol.submit(state, built, j["task"], data)
                parallel.bind(state, j["task"], "agent-" + j["mode"])
                protocol.accept(state, built, j["task"], "agent-" + j["mode"])
        self.fail("nonconverging test graph")


class Phrases(ProjectCase):
    def test_both_languages_take_the_same_values_and_every_phrase_asked_for_exists(self):
        en, ko = messages.STR["en"], messages.STR["ko"]
        fields = lambda text: sorted(name for _, name, _, _ in Formatter().parse(text) if name)
        for key in en:
            self.assertEqual(fields(en[key]), fields(ko[key]), key)
            self.assertIsNone(re.search("[\uac00-\ud7a3]", en[key]), key)
        for module in Path(__file__).resolve().parent.glob("*.py"):
            # a key put together with `+` is not a whole one
            for key in re.findall(r"""\bsay\(["'](\w+)["'](?! *\+)""", module.read_text(encoding="utf-8")):
                self.assertIn(key, en, module.name)

    def test_the_notes_of_the_map_follow_a_change_of_language(self):
        self.put("lib/broken.py", "def (:\n")
        self.plan()
        self.assertIn("lib/broken.py:1 · Python 구문 해석 실패", read("map.json")["notes"])
        home = storage.home()
        self.put(home / ".the-factory/PROJECT.md", "language: en\n")
        with storage.target(Path.cwd(), storage.RECORDS):
            self.plan()
            self.assertIn("lib/broken.py:1 · Python syntax could not be parsed", read("map.json")["notes"])


class Repository(ProjectCase):
    def test_refill_while_sibling_is_running(self):
        self.put("extra/data.py", "n = 1")
        self.start()
        initial = self.advance(slots=2)
        self.assertEqual(len(initial["tasks"]), 2)
        first, slow = initial["tasks"]
        self.assertFalse(self.advance()["tasks"])
        state, built, body, data = self.prepare(first["task"])
        protocol.submit(state, built, first["task"], data)
        parallel.bind(state, first["task"], "one")
        protocol.accept(state, built, first["task"], "one")
        more = self.advance()
        self.assertEqual(len(more["tasks"]), 1)
        self.assertEqual([t["task"] for t in more["active"]], [slow["task"]])
        self.assertEqual({first["area"], slow["area"], more["tasks"][0]["area"]}, {"@config", "lib", "extra"})
        self.assertEqual(more["wave"], initial["wave"])

    def test_parallel_budget_tracks_pressure_and_completed_work(self):
        for n in range(8):
            self.put(f"m{n}/x.py", "pass")
        self.start()
        first = self.advance(9)
        self.assertEqual(first["limit"], 6)
        self.assertEqual(self.advance(9)["limit"], 6)  # polling cannot raise the limit
        task = first["tasks"][0]["task"]
        state, built, _, data = self.prepare(task)
        protocol.submit(state, built, task, data)
        parallel.bind(state, task, "reviewer")
        protocol.accept(state, built, task, "reviewer")
        grown = self.advance(9)
        self.assertEqual((grown["limit"], len(grown["tasks"])), (7, 2))
        for sample, limit in [((0.9, 50), 1), ((0.2, 15), 1), ((None, 5), 0), ((0.2, 6), 1), ((None, None), 1)]:
            result = self.advance(9, sample)
            self.assertEqual(result["limit"], limit, sample)
            self.assertEqual(len(result["active"]), 7)
            self.assertFalse(result["tasks"])
        self.assertEqual(self.advance(0)["limit"], 0)

    def test_recovery_after_completion_during_memory_pause_starts_at_one(self):
        self.start()
        task = self.advance(1)["tasks"][0]["task"]
        self.assertEqual(self.advance(4, (0.1, 5))["limit"], 0)
        state, built, _, data = self.prepare(task)
        parallel.bind(state, task, "slow")
        protocol.submit(state, built, task, data)
        protocol.accept(state, built, task, "slow")
        self.assertEqual(self.advance(4, (0.2, 50))["limit"], 1)

    def test_slot_and_pressure_boundaries(self):
        self.start()
        with self.assertRaises(ValueError):
            self.advance(-1)
        for cpu, free, limit in [(0.899, 15.1, 3), (0.9, 16, 1), (0.1, 5.1, 1), (0.1, 5, 0), (0.1, 4.9, 0)]:
            self.assertEqual(self.advance(3, (cpu, free))["limit"], limit)
        self.assertFalse(self.advance(0)["tasks"])
        self.assertEqual(self.advance(1)["limit"], 1)

    def test_pressure_applies_to_connections_and_independent_challenges(self):
        self.put("service/second.py", "from lib.value import read")
        self.start()
        self.complete()
        self.put("lib/value.py", "def read(n): return n")
        self.start()
        task = self.advance(3)["tasks"][0]["task"]
        state, built, _, data = self.prepare(task, {"read": "requires n"}, issue=True)
        parallel.bind(state, task, "writer")
        protocol.submit(state, built, task, data)
        protocol.accept(state, built, task, "writer")
        paused = self.advance(3, (0.1, 4))
        self.assertEqual((paused["tasks"], paused["pending"]), ([], 2))
        for area in ("app", "service"):
            (job,) = self.advance(3, (0.95, 50))["tasks"]
            self.assertEqual((job["mode"], job["area"]), ("connect", area))
            state, built, _, data = self.prepare(job["task"])
            parallel.bind(state, job["task"], area)
            protocol.submit(state, built, job["task"], data)
            protocol.accept(state, built, job["task"], area)
        self.assertFalse(self.advance(3, (0.2, 0))["tasks"])
        self.assertEqual(self.complete(), [("lib", "challenge")])

    def test_release_fences_late_submission(self):
        self.start()
        first, slow = self.advance()["tasks"]
        old = first["task"]
        state, built, _, data = self.prepare(old)
        parallel.release(state, old)
        replacement = self.advance()
        self.assertEqual([(t["area"], t["task"]) for t in replacement["active"]], [(slow["area"], slow["task"])])
        (retry,) = replacement["tasks"]
        self.assertEqual(retry["area"], first["area"])
        self.assertNotEqual(retry["task"], old)
        with self.assertRaises(ValueError):
            protocol.submit(read("state.json"), built, old, data)

    def test_leases_survive_resume_and_expire_without_losing_submissions(self):
        self.start()
        with patch("time.time", return_value=100) as clock:
            done, lost = (t["task"] for t in self.advance()["tasks"])
            parallel.bind(read("state.json"), done, "one")
            with self.assertRaises(ValueError):
                parallel.bind(read("state.json"), lost, "one")
            bound = parallel.bind(read("state.json"), lost, "two")
            state, built, _, data = self.prepare(done)
            protocol.submit(state, built, done, data)
            with self.assertRaises(ValueError):
                protocol.submit(state, built, done, data)
            self.assertEqual(self.plan()["status"], "running")
            clock.return_value = bound["until"] - 1
            renewed = parallel.bind(read("state.json"), lost, "two")
            clock.return_value = bound["until"]
            self.assertFalse(self.advance()["tasks"])
            clock.return_value = renewed["until"]
            retry = self.advance()
            self.assertEqual(len(retry["tasks"]), 1)
            (ready,) = retry["active"]
            self.assertEqual((ready["task"], ready["submitted"], ready["agent"]), (done, True, "one"))
            with self.assertRaises(ValueError):
                protocol.accept(read("state.json"), built, done, "two")
            protocol.accept(read("state.json"), built, done, "one")
            with self.assertRaises(ValueError):
                self.prepare(lost)

    def test_completed_submission_needs_an_owner_and_cannot_be_released_by_mistake(self):
        self.start()
        task = self.advance(slots=1)["tasks"][0]["task"]
        state, built, _, data = self.prepare(task)
        protocol.submit(state, built, task, data)
        with self.assertRaises(ValueError):
            protocol.accept(state, built, task, "unknown")
        with self.assertRaises(ValueError):
            parallel.release(state, task)
        parallel.bind(state, task, "owner")
        protocol.accept(state, built, task, "owner")
        self.assertEqual(len(self.complete()), 2)

    def test_concurrent_dispatch(self):
        for i in range(6):
            self.put(f"lib{i}/value.py", "pass")
        self.start()

        def request(_):
            with locked(False):
                return self.advance(2)["tasks"]

        with ThreadPoolExecutor(max_workers=6) as pool:
            claims = [item["task"] for batch in pool.map(request, range(6)) for item in batch]
        self.assertEqual((len(claims), len(set(claims))), (2, 2))
        self.assertEqual(len(self.advance()["active"]), 2)

    def test_resume_older_submitted_task_without_reassigning_it(self):
        self.start()
        task = self.advance(1)["tasks"][0]["task"]
        state, built, _, data = self.prepare(task)
        protocol.submit(state, built, task, data)
        # A 0.2 run has task files but no lease or controller in its journal.
        del state["queue"][task]["lease"], state["parallelism"]
        write("state.json", state)
        resumed = self.advance(1)
        self.assertEqual(resumed["tasks"], [])
        self.assertTrue(resumed["active"][0]["submitted"])
        state = read("state.json")
        parallel.bind(state, task, "original")
        protocol.accept(state, built, task, "original")
        self.assertEqual(len(self.complete()), 2)

    def test_memory_pause_and_recovery_are_visible_in_the_report(self):
        self.start()
        paused = self.advance(3, (0.5, 5))
        self.assertEqual(paused["limit"], 0)
        self.assertFalse(paused["tasks"] or paused["active"])
        self.assertEqual(len(self.complete()), 3)
        state = read("state.json")
        run = read(f"runs/{state['latest']}.json")
        self.assertEqual(run["parallelism"]["completed"], len(run["events"]))
        self.assertEqual(run["parallelism"]["reasons"]["memory-critical"], 1)
        self.assertEqual(run["events"][0]["allocation"]["limit"], 1)
        with contextlib.redirect_stdout(StringIO()) as output:
            render.report(state, "cli", summary=True)
        for report in (output.getvalue(), local("report.html").read_text()):
            self.assertIn("최대 동시 배정 1개", report)
            self.assertIn("메모리 부족으로 보류 1회", report)

    def test_platform_readings_and_restricted_shell(self):
        with patch("os.getloadavg", return_value=(4, 2, 1)), patch("os.cpu_count", return_value=8):
            with patch("sys.platform", "darwin"), patch("subprocess.check_output") as command:
                command.return_value = "System-wide memory free percentage: 39%\n"
                self.assertEqual(parallel.sample(), (0.5, 39))
                self.assertEqual(command.call_args.args[0], ["/usr/bin/memory_pressure", "-Q"])
                command.side_effect = PermissionError
                self.assertEqual(parallel.sample(), (0.5, None))
            with patch("sys.platform", "linux"), patch.object(Path, "read_text") as read_file:
                read_file.return_value = "MemTotal: 1000 kB\nMemFree: 24 kB\nMemAvailable: 320 kB\n"
                self.assertEqual(parallel.sample(), (0.5, 32))
                read_file.return_value = "MemTotal: 1000 kB\nMemAvailable: 51 kB\n"
                self.assertEqual(parallel.sample(), (0.5, 5.1))
                read_file.return_value = "MemTotal: 0 kB\n"
                self.assertEqual(parallel.sample(), (0.5, None))

    def test_approval_resume_noop_and_ignore(self):
        p = self.plan()
        self.assertEqual((p["files"], p["bundles"]), (3, 3))
        self.tools.assert_not_called()
        with self.assertRaises(ValueError):
            self.advance()
        self.start()
        t = self.advance(slots=1)["tasks"][0]["task"]
        state, built, body, data = self.prepare(t)
        parallel.bind(state, t, "first")
        protocol.submit(state, built, t, data)
        protocol.accept(state, built, t, "first")
        resumed = self.plan()
        self.assertEqual(resumed["reviews"], 2)
        self.assertEqual(len(self.complete()), 2)
        previous = self.plan()
        self.assertTrue(previous["unchanged"])
        self.assertEqual(
            {k: previous[k] for k in ("status", "snapshot", "records", "old_records", "tasks")},
            {
                "status": "complete",
                "snapshot": read("state.json")["snapshot"],
                "records": str(local(".")),
                "old_records": [],
                "tasks": [],
            },
        )
        self.tools.assert_called_once()
        self.assertEqual(sorted(os.listdir()), [".git", "app", "dist", "docs", "lib", "pyproject.toml"])
        self.put("lib/value.py", "def read(): return 2")
        self.assertNotEqual(self.plan()["run"], p["run"])

    def test_resume_rejects_invalid_id_before_displaying_approval(self):
        self.start()
        state = read("state.json")
        state["run"] += "\ninvalid approval text"
        write("state.json", state)
        with self.assertRaisesRegex(ValueError, "손상"):
            self.plan()

    def test_propagate_only_changed_contract(self):
        self.put("top/view.py", "import app.entry")
        self.start()
        self.assertEqual(len(self.complete()), 4)
        self.put("lib/value.py", "def read(): return 42")
        self.start()
        self.assertEqual(self.complete(), [("lib", "review")])
        self.put("lib/value.py", "def read(a): return a")
        self.start()
        self.assertEqual(self.complete({"lib": {"call": "arg"}}), [("lib", "review"), ("app", "connect")])
        self.put("lib/value.py", "def read(a,b): return a+b")
        self.start()
        self.assertEqual(
            self.complete({"lib": {"call": "two args"}, "app": {"call": "changed"}}),
            [("lib", "review"), ("app", "connect"), ("top", "connect")],
        )
        self.assertTrue(self.plan()["unchanged"])

    def test_cycles_and_disconnect(self):
        self.put("lib/value.py", "import app.entry")
        self.start()
        self.assertEqual(len(read("graph.json")["cycles"]), 1)
        jobs = self.complete()
        self.assertCountEqual([a for a, m in jobs if m == "connect"], ["lib", "app"])
        Path("lib/value.py").unlink()
        self.start()
        self.assertEqual(self.complete(), [("app", "connect")])
        self.put("lib/value.py", "def read(): pass")
        self.start()
        self.assertEqual(self.complete(), [("lib", "review"), ("app", "connect")])

    def test_rebuttal_and_schema(self):
        self.start()
        for j in self.advance()["tasks"]:
            t = j["task"]
            state, built, body, data = self.prepare(t, issue=j["area"] == "lib")
            with self.assertRaises(ValueError):
                protocol.submit(state, built, t, {**data, "receipt": ""})
            if data["issues"]:
                invalid = {**data, "issues": [{**data["issues"][0], "line": 999}]}
                with self.assertRaises(ValueError):
                    protocol.submit(state, built, t, invalid)
            protocol.submit(state, built, t, data)
            parallel.bind(state, t, "first")
            protocol.accept(state, built, t, "first")
        t = self.advance()["tasks"][0]["task"]
        state, built, body, data = self.prepare(t)
        with self.assertRaises(ValueError):
            protocol.submit(state, built, t, {**data, "checks": {}})
        parallel.bind(state, t, "first")
        protocol.submit(state, built, t, data)
        protocol.accept(state, built, t, "first")
        t = self.advance()["tasks"][0]["task"]
        state, built, body, data = self.prepare(t, decision="reject")
        protocol.submit(state, built, t, data)
        parallel.bind(state, t, "first")
        with self.assertRaises(ValueError):
            protocol.accept(state, built, t, "first")
        parallel.release(state, t, discard=True)
        t = self.advance()["tasks"][0]["task"]
        state, built, body, data = self.prepare(t, decision="reject")
        parallel.bind(state, t, "second")
        protocol.submit(state, built, t, data)
        protocol.accept(state, built, t, "second")
        self.assertEqual(self.advance()["counts"]["high"], 0)

    def test_report_and_stable_suppression(self):
        self.start()
        self.complete(issue_in="app")
        state = read("state.json")
        issue = render.view(state)["items"][0]
        key = issue["id"]
        self.assertEqual(key, protocol.identifier({**issue, "line": 55, "title": "reworded"}))
        self.assertNotIn("<script>boom()", local("report.html").read_text())
        with self.assertRaises(ValueError):
            engine.disposition(state, key, "  ")
        engine.disposition(state, key, "정상 동작")
        self.put("app/entry.py", "from lib.value import read\nread()\n")
        self.start()
        self.complete(issue_in="app")
        state = read("state.json")
        self.assertEqual(render.view(state)["counts"]["high"], 0)
        self.assertNotIn(key, local("report.html").read_text())
        with contextlib.redirect_stdout(StringIO()) as buf:
            render.report(state, "cli", status="ignored")
        self.assertIn("정상 동작", buf.getvalue())
        before = local("report.html").read_bytes()
        render.report(state, "html", area="missing")
        self.assertEqual(before, local("report.html").read_bytes())
        engine.disposition(state, key, None)
        self.assertEqual(render.view(state)["counts"]["high"], 1)
        self.assertEqual(state, read("state.json"))

    def test_concurrent_first_runs_share_one_run(self):
        with ThreadPoolExecutor(2) as pool:
            runs = list(pool.map(lambda _: self.plan()["run"], range(2)))
        self.assertEqual(runs[0], runs[1])

    def test_no_symlink_escape(self):
        top, records = Path.cwd(), local(".")
        for link, to in [(records.parent, top / "lib"), (records, top / "lib"), (records, records.parents[1])]:
            with self.subTest(link=link.name, to=to.name):
                link.parent.mkdir(exist_ok=True)
                link.symlink_to(to)
                with self.assertRaisesRegex(ValueError, "심볼릭 링크"):
                    storage.locate(top)
                link.unlink()
        self.plan()
        local("bundles").symlink_to(top / "lib")
        with self.assertRaisesRegex(ValueError, "링크"):
            write("bundles/x.json", {})
        self.assertEqual(os.listdir("lib"), ["value.py"])

    def test_git_inventory_unknown_language_and_extensionless_entry(self):
        Path("pyproject.toml").unlink()
        self.put("bin/launch", "#!/usr/bin/env sh\n. ../core/helper.opaque\n")
        self.put("core/helper.opaque", "export value\n")
        self.put("assets/data", "raw bytes")
        self.put("README.md", "manual")
        self.put("core/binary", "x\x00y")
        self.put(".env", "SECRET=x")
        self.put(".gitattributes", "copies/** linguist-generated\nthird/** linguist-vendored\n")
        self.put("copies/item.opaque", "copy")
        self.put("third/item.opaque", "vendor")
        self.git("add", "bin", "core", "copies", "third", ".gitattributes")
        mapping = discovery.discover()
        self.assertIn("bin/launch", mapping["files"])
        self.assertIn("core/helper.opaque", mapping["files"])
        for name in ("assets/data", "README.md", "core/binary", ".env", "copies/item.opaque", "third/item.opaque"):
            self.assertNotIn(name, mapping["files"], name)
        built = graph.build(mapping)
        self.assertIn("bin/launch", mapping["entries"])
        self.assertEqual(next(b for b in built["bundles"].values() if b["area"] == "bin")["layer"], 1)

    def test_committing_an_untracked_file_as_it_is_keeps_the_snapshot_and_the_run(self):
        before = self.plan()
        self.assertEqual(
            before["untracked"], {"count": 3, "names": ["app/entry.py", "lib/value.py", "pyproject.toml"]}
        )
        self.git("add", "lib")
        self.git("-c", "user.name=t", "-c", "user.email=t@example.com", "commit", "-q", "-m", "as it is")
        after = self.plan()
        self.assertEqual((after["run"], after["snapshot"]), (before["run"], before["snapshot"]))
        self.assertEqual(after["untracked"], {"count": 2, "names": ["app/entry.py", "pyproject.toml"]})

    def test_names_that_only_look_like_secret_files_stay(self):
        names = {f"lib/{name}.py" for name in ("id_card", "kubeconfig", "tfvars", "service-account", "keystore")}
        for name in names:
            self.put(name, "value = 1\n")
        self.assertLessEqual(names, set(discovery.discover()["files"]))

    def test_a_secret_file_with_a_git_attribute_is_not_named_as_excluded(self):
        self.put(".gitattributes", "*.keystore binary\n*.bin binary\n")
        self.put("lib/release.keystore", "x")
        self.put("lib/data.bin", "x")
        mapping = discovery.discover()
        self.assertIn("lib/data.bin", mapping["excluded"])
        self.assertNotIn("lib/release.keystore", {**mapping["excluded"], **mapping["files"]})

    def test_generic_language_propagation(self):
        self.put("other/Makefile", "test:\n\t@true\n")
        self.put("other/lib/a.fable", "export api")
        self.put("other/app/entry", 'include "../lib/a.fable"')
        self.start()
        self.assertIn(["other", "make test"], read("map.json")["checks"])
        self.complete()
        self.put("other/lib/a.fable", "export api\n# internal change")
        self.start()
        self.assertEqual(self.complete(), [("other/lib", "review")])
        self.put("other/lib/a.fable", "export api(x)")
        self.start()
        self.assertEqual(
            self.complete({"other/lib": {"api": "x"}}), [("other/lib", "review"), ("other/app", "connect")]
        )
        self.assertTrue(self.plan()["unchanged"])

    def test_nested_repository_out_of_scope(self):
        self.put("child/Makefile", "test:\n\t@true\n")
        self.put("child/lib/entry", "unrelated code")
        self.git("add", "child")
        self.git("init", "-q", "child")
        with patch("discovery.source", wraps=discovery.source) as opened:
            mapping = discovery.discover()
        self.assertFalse(any(c.args[0].startswith("child/") for c in opened.call_args_list))
        self.assertFalse(any(path.startswith("child/") for path in mapping["files"]))
        self.assertNotIn(["child", "make test"], mapping["checks"])

    def test_language_neutral_graph_metadata(self):
        Path("pyproject.toml").unlink()
        self.put("core/helper.opaque", "custom syntax")
        self.put("cli/start", "CALL HELPER")
        self.put(
            local("project.json"),
            '{"version":2,"roots":["core","cli"],"entries":["cli/start"],"edges":{"cli/start":["core/helper.opaque"]}}',
        )
        mapping = discovery.discover()
        self.assertEqual(set(mapping["files"]), {"core/helper.opaque", "cli/start"})
        self.assertEqual(mapping["entries"], ["cli/start"])
        self.assertEqual(graph.build(mapping)["layers"], 2)
        self.put(local("project.json"), '{"version":2,"roots":["../parent"]}')
        with self.assertRaises(ValueError):
            discovery.discover()

    def test_imports_across_language_boundaries(self):
        self.put("engine/Cargo.toml", '[package]\nname="x"\nversion="0.1.0"\n')
        self.put("engine/src/main.rs", "use crate::math::add;\nfn main() {}")
        self.put("engine/src/math/mod.rs", "pub fn add() {}")
        self.put("native/include/header.h", "int f(void);")
        self.put("native/app/main.c", '#include "../include/header.h"')
        self.put("other/src/acme/model/Api.fable", "package acme.model\nclass Api")
        self.put("other/src/acme/cli/Entry.mystery", "import acme.model.Api")
        self.put("site/package.json", '{"name":"demo"}')
        self.put("site/code/entry.ts", 'import "../embedded/part.fable"')
        self.put("site/embedded/part.fable", "value")
        mapping = discovery.discover()
        levels = {b["area"]: b["layer"] for b in graph.build(mapping)["bundles"].values()}
        for area in ["engine/src", "native/app", "other/src/acme/cli", "site/code"]:
            self.assertEqual(levels[area], 1, area)

    def test_no_manifest(self):
        Path("pyproject.toml").unlink()
        with self.assertRaisesRegex(ValueError, "메타데이터"):
            self.plan()

    def test_metadata_and_config_only(self):
        self.start()
        self.complete()
        self.put("pyproject.toml", '[project]\nname = "renamed"')
        self.start()
        self.assertEqual(self.complete(), [("@config", "review")])
        self.put("lib/new.py", "print(1)")
        self.start()
        self.assertEqual(self.complete(), [("lib", "review")])

    def test_stale_plan(self):
        self.start()
        self.put("lib/value.py", "modified = True")
        with self.assertRaisesRegex(ValueError, "변경"):
            self.complete()
        self.start()
        self.complete()
        self.assertEqual(read("state.json")["status"], "complete")

    def test_large_file_no_missing_lines(self):
        with patch.object(graph, "BUDGET", 100):
            self.put("lib/value.py", "def sample():\n    return 1\n" * 35)
            self.start()
            bundles = read("graph.json")["bundles"]
            spans = [p for b in bundles.values() for p in b["parts"] if p["path"] == "lib/value.py"]
            self.assertGreater(len(spans), 1)
            self.assertEqual([n for p in spans for n in range(p["first"], p["last"] + 1)], list(range(1, 71)))

    def test_mixed_workspace(self):
        self.put("go/go.mod", "module acme/repo")
        self.put("go/common/a.go", "package common")
        self.put("go/cli/main.go", 'package main\nimport c "acme/repo/common"\nfunc main(){}')
        self.put("js/package.json", '{"name":"site","scripts":{"lint":"eslint ."}}')
        self.put(
            "js/tsconfig.json",
            """{
          // aliases
          "include":["src/**/*"], "exclude":["src/tmp"],
          "compilerOptions":{"paths":{"@/*":["src/*"]},},
        }""",
        )
        self.put("js/src/main.ts", 'import { add } from "@/tools/math";')
        self.put("js/src/tools/math.ts", "export const add = (a,b) => a+b")
        self.put("js/src/tmp/copy.ts", "throw 1")
        self.put("jvm/build.gradle.kts", "plugins {}")
        self.put("jvm/src/main/kotlin/foo/Lib.kt", "package foo\nclass Lib")
        self.put("jvm/src/main/kotlin/app/Main.kt", "package app\nimport foo.Lib\nfun main() {}")
        mapping = discovery.discover()
        bundles = graph.build(mapping)["bundles"]
        levels = {b["area"]: b["layer"] for b in bundles.values()}
        for name in ["jvm/src/main/kotlin/app", "go/cli", "js/src"]:
            self.assertEqual(levels[name], 1, name)
        self.assertNotIn("js/src/tmp", levels)
        self.assertIn("go/cli/main.go", mapping["entries"])
        self.assertIn(["js", "npm run lint"], mapping["checks"])

    def test_static_facts_used_across_metadata_and_file_changes(self):
        self.start()
        self.complete()
        self.put("lib/value.py", "def read(): return 2")
        with patch.object(graph, "analyze", wraps=graph.analyze) as parse:
            self.start()
            self.assertEqual([c.args[0] for c in parse.call_args_list], ["lib/value.py"])
        self.complete()
        with patch.object(graph, "analyze", side_effect=AssertionError):
            self.assertTrue(self.plan()["unchanged"])

    def test_configured_source_roots(self):
        self.put("pyproject.toml", '[tool.setuptools.packages.find]\nwhere = ["lib", "app"]\n')
        self.put("trash/example.py", "pass")
        self.put("tests/value_test.py", "pass")
        self.put("lib/compiled.py", "# @generated by tool")
        mapping = discovery.discover()
        self.assertIn("tests/value_test.py", mapping["files"])
        self.assertNotIn("trash/example.py", mapping["files"])
        self.assertNotIn("lib/compiled.py", mapping["files"])

    def test_report_without_records_creates_nothing(self):
        command = ["sh", health_fixture.LAUNCHER, "report"]
        result = subprocess.run(command, capture_output=True, text=True)
        self.assertEqual(result.returncode, 2, result.stderr)
        self.assertFalse(local(".").parent.exists())

    def test_no_unsandboxed_fallback(self):
        mapping = discovery.discover()
        patch("checks.isolation", return_value=[]).start()
        patch("checks.shutil.which", return_value="/bin/false").start()
        with tempfile.TemporaryDirectory() as folder, patch("checks.subprocess.Popen") as popen:
            self.assertEqual(checks.execute(Path(folder), mapping, ".", "pytest")[0], "skipped")
            popen.assert_not_called()

    def test_tool_input_cannot_escape_workspace(self):
        with tempfile.TemporaryDirectory() as folder, patch("checks.shutil.which", return_value="/bin/false"):
            with self.assertRaises(ValueError):
                checks.execute(Path(folder), {"files": {"../escape/value.py": {}}}, ".", "go vet ./...")
            with self.assertRaises(ValueError):
                checks.execute(Path(folder), {"files": {}}, "..", "go test ./...")

    def test_previous_report_survives_interruption(self):
        self.start()
        self.complete(issue_in="app")
        prev = read("state.json")["latest"]
        self.put("app/entry.py", "pass")
        self.start()
        state = read("state.json")
        self.assertTrue(render.view(state)["incomplete"])
        self.assertEqual(render.report(state)["run"], prev)
        self.complete()
        self.assertEqual(len(render.view(read("state.json"), status="resolved")["items"]), 1)

    def test_do_not_report_unconfirmed_candidates(self):
        self.start()
        self.complete(issue_in="app", decision="uncertain")
        data = render.view(read("state.json"))
        self.assertEqual(data["items"], [])
        self.assertEqual(len(data["run"]["unverified"]), 1)
        self.assertNotIn("boom()", local("report.html").read_text())

    def test_deep_graph(self):
        edges = {str(i): {str(i - 1)} if i else set() for i in range(2500)}
        depths, groups = graph.layers(edges)
        self.assertFalse(groups)
        self.assertEqual(depths["2499"], 2499)


class Places(health_fixture.HealthCase):
    """Which repository, which home and which folder a path leads to."""

    def name(self, path):
        return storage.locate(path)[1].name

    def test_main_puts_the_process_back(self):
        repo = self.make_repo("alpha-svc")
        self.addCleanup(os.umask, os.umask(0o022))
        self.addCleanup(os.chdir, os.getcwd())
        os.chdir(self.tmp)
        for args in (["plan"], ["start", "wrong"]):
            self.main(*args, repo=repo)
            self.assertEqual(os.getcwd(), self.tmp)
            mask = os.umask(0o022)
            self.assertEqual(mask, 0o022)
            self.assertIsNone(storage.RECORDS)

    def test_git_variables_of_the_caller_do_not_choose_the_repository(self):
        repo, other = self.make_repo("alpha-svc"), self.make_repo("beta-svc")
        with patch.dict(os.environ, {"GIT_DIR": other + "/.git", "GIT_WORK_TREE": other}):
            self.assertEqual(storage.locate(repo), (repo, Path(self.records("alpha-svc"))))

    def test_a_marker_that_leads_to_no_home_counts_as_none(self):
        repo = self.make_repo("alpha-svc", inside=False)
        for text in (self.tmp, "../../home", ""):
            self.put(repo, ".git/info/the-factory-home", text)
            with self.subTest(text), self.assertRaisesRegex(ValueError, "/the-factory:init"):
                storage.locate(repo)

    def test_a_worktree_with_its_own_copy_of_the_home_follows_the_marker(self):
        self.git(self.home, "init", "-q")
        self.commit(self.home)
        tree = os.path.join(self.tmp, "copy")
        self.git(self.home, "worktree", "add", "-q", tree)
        self.assertEqual(storage.locate(tree)[1], Path(tree, ".the-factory/health/home"))
        self.put(self.home, ".git/info/the-factory-home", self.home)
        self.assertEqual(storage.locate(tree), (tree, Path(self.records("home"))))

    def test_names_never_leave_the_health_folder_or_collide(self):
        repo = self.make_repo("group/svc", registered=False)
        self.assertEqual(self.name(repo), "group-svc")
        self.register("group-svc", self.make_repo("other", registered=False))
        with self.assertRaisesRegex(ValueError, "이미 다른 저장소의 이름"):
            storage.locate(repo)
        self.register("../../x", repo)
        self.assertEqual(self.name(repo), "..-..-x")
        self._rows = [("..", "group/svc")]
        self.write_profile()
        with self.assertRaisesRegex(ValueError, "기록 폴더 이름"):
            storage.locate(repo)

    def test_a_row_is_matched_by_repository_not_by_text(self):
        repo = self.make_repo("alpha-svc", inside=False, registered=False)
        os.symlink(repo, os.path.join(self.home, "link"))
        self._rows = [("gone", "missing"), ("`short`", "`link`")]
        self.write_profile()
        self.assertEqual(self.name(repo), "short")
        self.assertEqual(self.name(os.path.join(repo, "lib", "value.py")), "short")

    def test_a_repository_git_cannot_read_is_an_error_of_its_own(self):
        broken = os.path.join(self.home, "broken")
        self.put(broken, ".git", "gitdir: /nowhere\n")
        with self.assertRaisesRegex(ValueError, "Cannot read") as caught:
            storage.locate(broken)
        self.assertNotIsInstance(caught.exception, storage.NotARepository)

    def test_outside_a_repository_without_records_lists_nothing(self):
        self.language = "en"
        self.write_profile()
        for path in (self.home, os.path.join(self.home, "missing")):
            result = self.main("plan", repo=path)
            self.assertEqual((result.code, result.out), (2, ""))
            self.assertIn("not in a git repository", result.err)

    def test_language_of_the_home(self):
        self.assertEqual(storage.language(self.home), "ko")
        self.language = "en"
        self.write_profile()
        self.assertEqual(storage.language(self.home), "en")

    def test_records_git_ignores_only_in_part_do_not_change_the_snapshot(self):
        self.git(self.home, "init", "-q")
        for name, text in health_fixture.FILES.items():
            self.put(self.home, name, text)
        self.put(self.home, ".gitignore", ".the-factory/PROJECT.md\n")
        first = self.ok(self.main("plan", repo=self.home))
        second = self.ok(self.main("plan", repo=self.home))
        self.assertEqual((first["run"], first["old_records"]), (second["run"], []))


class Parts(unittest.TestCase):
    @staticmethod
    def joined(texts):
        """Every record of `texts` in order. Checks the size, the header and the FILE line of each part."""
        records, file = [], None
        for n, text in enumerate(texts, 1):
            assert len(text) + 1 <= protocol.PART_CHARS, (n, len(text))
            head, *body = text.split("\n")
            assert head == f"part {n}/{len(texts)}", head
            if n > 1 and body[0] == file:
                body = body[1:]
            elif body[0].split(" ")[0].isdigit():
                raise AssertionError(f"part {n} has no FILE line")
            for at, line in enumerate(body):
                if line.startswith(">> "):
                    assert at == 0 and len(line) > 3, (n, at)
                    records[-1] += line[3:]
                    continue
                file = line if line.startswith("FILE ") else file
                records.append(line)
        return records

    def test_no_record_is_lost_around_the_limit(self):
        file = 'FILE "a.py" 1 3'
        for size in [*range(19_850, 20_050), *range(39_850, 40_050), 100_000]:
            records = [("mode 1", None), (file, None), *((f"{n} {'x' * size}", file) for n in (1, 2, 3))]
            records.append(("receipt 0", None))
            self.assertEqual(self.joined(protocol.split(records)), [text for text, _ in records], size)

    def test_a_line_that_fits_a_part_is_never_cut(self):
        file = 'FILE "a.py" 1 3'
        records = [(file, None), *((f"{n} {'x' * 19_000}", file) for n in (1, 2, 3)), ("receipt 0", None)]
        texts = protocol.split(records)
        self.assertEqual(len(texts), 3)
        self.assertNotIn("\n>> ", "".join(texts))

    def test_a_long_record_before_the_sources_is_cut_too(self):
        records = [("imports " + "y" * 50_000, None), ("FILE \"a.py\" 1 1", None), ("1 x", 'FILE "a.py" 1 1')]
        texts = protocol.split(records)
        self.assertEqual(len(texts), 3)
        self.assertEqual(self.joined(texts), [text for text, _ in records])


class Records(health_fixture.HealthCase):
    language = "en"

    def test_part_out_of_range_leaves_no_receipt(self):
        repo = self.make_repo("alpha-svc")
        run = self.ok(self.main("plan", repo=repo))["run"]
        self.ok(self.main("start", run, repo=repo))
        task = self.ok(self.main("next", repo=repo))["tasks"][0]["task"]
        receipt = Path(self.records("alpha-svc"), "work", run, task + ".read.json")
        for part in ("0", "-1", "2"):
            self.assertEqual(self.main("show", task, "--part", part, repo=repo).code, 2)
            self.assertFalse(receipt.exists(), part)
        shown = self.show(task, repo)
        self.assertEqual(shown["language"], "en")
        self.language = "ko"
        self.write_profile()
        again = self.show(task, repo)
        self.assertEqual((again["language"], again["receipt"]), ("ko", shown["receipt"]))

    def test_removing_old_records_is_told_in_the_language_of_the_home(self):
        repo = self.make_repo("alpha-svc")
        self.put(self.home, ".the-factory/HEALTH.md", "old")
        planned = self.main("plan", repo=repo)
        self.assertEqual(
            planned.err,
            "Health Keeper · Starting the check will remove these records of the old form: .the-factory/HEALTH.md\n",
        )
        started = self.main("start", self.ok(planned)["run"], repo=repo)
        self.assertIn("Health Keeper · Removed records of the old form: .the-factory/HEALTH.md\n", started.err)

    def test_old_leftovers_beside_a_finished_check_are_named_and_stay(self):
        repo = self.make_repo("alpha-svc")
        run = self.complete(repo)["run"]
        leftover = self.put(self.records("alpha-svc"), "map.md", "old")
        planned = self.ok(self.main("plan", repo=repo))
        self.assertEqual(planned["old_records"], [".the-factory/health/alpha-svc/map.md"])
        self.assertTrue(os.path.exists(leftover))
        self.assertEqual((planned["run"], planned["unchanged"]), (run, True))

    def test_a_link_is_removed_and_not_what_it_leads_to(self):
        repo = self.make_repo("alpha-svc")
        kept = self.put(self.tmp, "elsewhere/x.md", "mine")
        os.makedirs(self.records("alpha-svc"))
        os.symlink(os.path.dirname(kept), os.path.join(self.records("alpha-svc"), "units"))
        os.symlink("nowhere", os.path.join(self.home, ".the-factory", "HEALTH.md"))
        links = [".the-factory/health/alpha-svc/units", ".the-factory/HEALTH.md"]
        planned = self.ok(self.main("plan", repo=repo))
        self.assertEqual(planned["old_records"], links)
        self.assertEqual(self.ok(self.main("start", planned["run"], repo=repo))["removed"], links)
        self.assertFalse(any(os.path.lexists(os.path.join(self.home, link)) for link in links))
        self.assertTrue(os.path.exists(kept))

    def test_an_old_state_is_no_check_and_an_unreadable_one_is_kept(self):
        repo = self.make_repo("alpha-svc")
        records = self.records("alpha-svc")
        self.put(records, "state.json", '{"version": 1}')
        self.put(records, "units/x.md", "old")
        self.put(self.home, ".the-factory/HEALTH.md", "old")
        for command in (["report"], ["ignore", "HK-1", "x"], ["restore", "HK-1"], ["next"]):
            result = self.main(*command, repo=repo)
            self.assertEqual(result.code, 2)
            self.assertIn("/the-factory:health-check", result.err)
            for path in (records + "/state.json", records + "/units/x.md", self.home + "/.the-factory/HEALTH.md"):
                self.assertTrue(os.path.exists(path), (command, path))
        state = self.put(records, "state.json", '{"version": 1, "snap')
        self.assertEqual(self.main("plan", repo=repo).code, 2)
        self.assertTrue(os.path.exists(state))
        self.assertTrue(os.path.exists(records + "/units/x.md"))

    def test_every_command_refuses_a_state_with_a_malformed_id(self):
        repo = self.make_repo("alpha-svc")
        run = self.ok(self.main("plan", repo=repo))["run"]
        path = Path(self.records("alpha-svc"), "state.json")
        good = json.loads(path.read_text())
        bad = [{"queue": {key: {}}} for key in ("", "a" * 13, "a" * 15, "A" * 14, "a" * 14 + "\n")]
        bad += [{"queue": {"a" * 14: {}, "x": {}}}, {"queue": []}, {"queue": None}]
        bad += [{"run": value} for value in (None, 1, "", run + "\n", run[:-1], run.lower(), "../" + run)]
        bad += [{"latest": value} for value in ("", 0, "../" + run)]
        for change in bad:
            path.write_text(json.dumps({**good, **change}))
            with self.subTest(change):
                self.assertIn("corrupt", self.main("next", repo=repo).err)
        before = path.read_bytes()
        commands = [["plan"], ["start", run], ["next"], ["show", "x"], ["accept", "x", "a"], ["release", "x"]]
        commands += [["bind", "x", "a"], ["wait", "x"], ["ignore", "x", "y"], ["restore", "x"], ["report"]]
        for command in commands:
            with self.subTest(command=command[0]):
                result = self.main(*command, repo=repo)
                self.assertEqual((result.code, result.out), (2, ""))
                self.assertIn("corrupt", result.err)
                self.assertEqual(path.read_bytes(), before)
        self.assertIn("corrupt", self.main("submit", "x", repo=repo, stdin="{}").err)

    def test_a_start_that_fails_on_the_way_keeps_the_old_records_and_can_be_repeated(self):
        repo = self.make_repo("alpha-svc")
        old = self.put(self.home, ".the-factory/HEALTH.md", "old")
        run = self.ok(self.main("plan", repo=repo))["run"]
        with patch("checks.collect", side_effect=OSError("disk")):
            self.assertEqual(self.main("start", run, repo=repo).code, 2)
        self.assertTrue(os.path.exists(old))
        self.assertEqual(self.ok(self.main("start", run, repo=repo))["removed"], [".the-factory/HEALTH.md"])


class Formats(unittest.TestCase):
    def test_a_markdown_cell_cannot_break_the_table_or_carry_markup(self):
        self.assertEqual(render.md("a | b\n<img> [x](y)\x07"), "a \\| b &lt;img&gt; \\[x\\](y)")

    def test_pdf_replaces_the_target_only_with_a_complete_file(self):
        with tempfile.TemporaryDirectory() as folder:
            records = Path(folder).resolve()
            target = records / "report.pdf"
            target.write_bytes(b"old")

            def chrome(content):
                def run(command, **kwargs):
                    out = next(a for a in command if a.startswith("--print-to-pdf=")).split("=", 1)[1]
                    Path(out).write_bytes(content)
                    return subprocess.CompletedProcess(command, 0, b"", b"")

                return run

            with patch("storage.RECORDS", records), patch("render.browser", return_value="/fake/chrome"):
                with patch("render.subprocess.run", chrome(b"%PDF-1.4 cut")), self.assertRaises(ValueError):
                    render.pdf("<p>", target)
                self.assertEqual(target.read_bytes(), b"old")
                with patch("render.subprocess.run", chrome(b"%PDF-1.4\n%%EOF\n")):
                    self.assertIsNone(render.pdf("<p>", target))
                self.assertEqual(target.read_bytes(), b"%PDF-1.4\n%%EOF\n")


class GivingUp(ProjectCase):
    """What a given-up task leaves behind when the bundle already has a record, or is part of a cycle."""

    def give_up(self, area, mode="review"):
        """Release the task of `area` until it is given up. Everything else handed out stays out."""
        for last in (False, True):
            step = self.advance(9)
            (task,) = [j["task"] for j in step["tasks"] + step["active"] if (j["area"], j["mode"]) == (area, mode)]
            self.assertEqual(
                parallel.release(read("state.json"), task, discard=last), {"released": task, "abandoned": last}
            )

    def finish(self, summaries=None, issue_in=None):
        """Do the tasks already out, then the rest."""
        done = []
        for _ in range(30):
            step = self.advance(9)
            if step["status"] == "complete":
                return done, read(f"runs/{step['run']}.json")
            for job in step["active"] + step["tasks"]:
                state, built, _, data = self.prepare(
                    job["task"], (summaries or {}).get(job["area"]), job["area"] == issue_in
                )
                protocol.submit(state, built, job["task"], data)
                parallel.bind(state, job["task"], "agent-" + job["mode"])
                protocol.accept(state, built, job["task"], "agent-" + job["mode"])
                done.append((job["area"], job["mode"]))
        self.fail("nonconverging test graph")

    def test_a_changed_bundle_left_unreviewed_keeps_its_findings_open(self):
        self.start()
        self.complete(issue_in="lib")
        self.put("lib/value.py", "def read(n): return n")
        self.start()
        self.give_up("lib")
        done, run = self.finish()
        self.assertEqual(done, [])
        for fmt, name in (("cli", None), ("markdown", "report.md")):
            with contextlib.redirect_stdout(StringIO()) as output:
                render.report(read("state.json"), fmt)
            self.assertIn("lib · 검토하지 못함", local(name).read_text() if name else output.getvalue())
        self.assertEqual([(i["area"], i["symbol"]) for i in run["issues"]], [("lib", "call")])
        self.assertEqual(render.view(read("state.json"))["statuses"], {"open": 1})
        # app did not change, but what it calls did and nobody looked at it.
        self.assertEqual(run["checked"], 0)
        self.assertEqual([n for n in run["notes"] if n.startswith("app → lib")], [
            "app → lib · " + messages.STR["ko"]["given_up_review"]
        ])
        self.start()
        done, run = self.finish({"lib": {"read": "requires n"}})
        self.assertEqual(done, [("lib", "review"), ("app", "connect")])
        self.assertEqual((run["checked"], run["unreviewed"]), (1, []))

    def test_an_importer_is_connected_once_the_bundle_has_a_record(self):
        self.start()
        self.give_up("lib")
        done, run = self.finish()
        self.assertCountEqual(done, [("@config", "review"), ("app", "review")])
        self.assertNotIn(run["unreviewed"][0]["key"], run["records"])
        self.start()
        self.assertEqual(self.finish()[0], [("lib", "review"), ("app", "connect")])
        self.assertTrue(self.plan()["unchanged"])

    def test_a_given_up_connect_is_not_counted_as_checked_and_is_due_again(self):
        self.start()
        self.complete()
        self.put("lib/value.py", "def read(n): return n")
        self.start()
        for job in self.advance(9)["tasks"]:
            state, built, _, data = self.prepare(job["task"], {"read": "requires n"})
            protocol.submit(state, built, job["task"], data)
            parallel.bind(state, job["task"], "one")
            protocol.accept(state, built, job["task"], "one")
        self.give_up("app", "connect")
        _, run = self.finish()
        self.assertEqual(run["checked"], 0)
        self.assertIn("app → lib · " + messages.STR["ko"]["given_up_connect"], run["notes"])
        self.start()
        done, run = self.finish()
        self.assertEqual((done, run["checked"]), ([("app", "connect")], 1))

    def test_a_given_up_connect_for_a_removed_bundle_ends(self):
        self.start()
        self.complete()
        Path("lib/value.py").unlink()
        self.start()
        self.give_up("app", "connect")
        _, run = self.finish()
        self.assertEqual([(u["area"], u["mode"]) for u in run["unreviewed"]], [("app", "connect")])

    def test_one_side_of_a_cycle_given_up(self):
        self.put("lib/value.py", "import app.entry")
        self.start()
        self.give_up("lib")
        done, run = self.finish()
        self.assertCountEqual(done, [("@config", "review"), ("app", "review"), ("app", "connect")])
        self.assertEqual([u["area"] for u in run["unreviewed"]], ["lib"])

    def test_findings_of_a_moved_file_are_not_counted_twice(self):
        self.start()
        self.complete(issue_in="lib")
        self.put("lib/value.py", "def read(n): return n")
        self.start()
        keys = {b["area"]: key for key, b in read("graph.json")["bundles"].items()}
        self.give_up("lib")
        # As if the file of the finding now belonged to app, whose reviewer found the same again.
        state = read("state.json")
        (finding,) = protocol.current(state, keys["lib"])["issues"]
        app = protocol.current(state, keys["app"])
        app["issues"] = [{**finding, "title": "again"}]
        protocol.save(state, keys["app"], app)
        write("state.json", state)
        _, run = self.finish()
        self.assertEqual([(i["area"], i["title"]) for i in run["issues"]], [("app", "again")])


if __name__ == "__main__":
    unittest.main()
