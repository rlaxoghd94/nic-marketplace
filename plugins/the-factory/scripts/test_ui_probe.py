#!/usr/bin/env python3
"""ui_probe.cjs against two pages served from tests/ui_page: one with a known defect per check, one clean.

Needs node and a Playwright that node can find (in NODE_PATH); skipped otherwise."""
import json
import os
import shutil
import socket
import subprocess
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
PROBE = os.path.join(HERE, "ui_probe.cjs")
PAGES = os.path.join(HERE, "tests", "ui_page")


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def probe(out, *extra, port=None, serve=True):
    port = port or free_port()
    cmd = ["node", PROBE, "--cwd", PAGES, "--url", "http://127.0.0.1:%d" % port, "--out", out, *extra]
    if serve:
        cmd += ["--serve", "python3 -m http.server %d --bind 127.0.0.1" % port]
    return subprocess.run(cmd, capture_output=True, text=True, timeout=180)


def available():
    if not shutil.which("node"):
        return False
    with tempfile.TemporaryDirectory() as d:
        return probe(d, "--pages", "/clean.html", "--widths", "390", "--no-shots").returncode == 0


@unittest.skipUnless(available(), "node with Playwright and a browser is not available")
class ProbeTests(unittest.TestCase):
    def setUp(self):
        self.out = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.out, True)

    def findings(self, page, width):
        with open(os.path.join(self.out, "probe.json"), encoding="utf-8") as f:
            data = json.load(f)
        return next(r for r in data["results"] if r["page"] == page and r["width"] == width)["findings"]

    def test_each_defect_of_the_fixture_page_is_found_and_the_clean_page_has_none(self):
        run = probe(self.out, "--pages", "/index.html,/clean.html", "--widths", "390,1440")
        self.assertEqual(run.returncode, 0, run.stdout + run.stderr)
        narrow = self.findings("/index.html", 390)
        by = {}
        for f in narrow:
            by.setdefault(f["check"], []).append(f)
        self.assertEqual(sorted(by), ["U1", "U2", "U4", "U5", "U6", "U7", "U8"])
        self.assertIn("boom from fixture", by["U1"][0]["detail"])
        self.assertIn("div.wide", by["U2"][0]["detail"])
        self.assertEqual([f["text"] for f in by["U4"]], ["No focus ring"])
        self.assertEqual([f["text"] for f in by["U5"]], ["Too faint to read"])
        self.assertIn("button.tiny", [f["where"].split(" > ")[-1] for f in by["U6"]])
        self.assertEqual([f["text"] for f in by["U7"]], ["This sentence is longer than its box"])
        self.assertEqual(sorted(f["where"].split(" > ")[-1] for f in by["U8"]), ["button.ok", "img", "input"])
        wide = {f["check"] for f in self.findings("/index.html", 1440)}
        self.assertNotIn("U2", wide)   # 900px fits in 1440
        self.assertNotIn("U6", wide)   # target size is a narrow-screen check
        self.assertEqual(self.findings("/clean.html", 390), [])
        self.assertEqual(self.findings("/clean.html", 1440), [])
        for shot in ("index-html-390.png", "clean-html-1440.png"):
            self.assertTrue(os.path.getsize(os.path.join(self.out, shot)) > 0)

    def test_a_finding_that_is_in_the_baseline_is_known_not_new(self):
        base = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, base, True)
        self.assertEqual(probe(base, "--pages", "/index.html", "--widths", "390", "--no-shots").returncode, 0)
        self.assertFalse([f for f in os.listdir(base) if f.endswith(".png")])
        run = probe(self.out, "--pages", "/index.html", "--widths", "390,1440", "--baseline", os.path.join(base, "probe.json"))
        self.assertEqual(run.returncode, 0, run.stdout + run.stderr)
        self.assertTrue(all(f["known"] for f in self.findings("/index.html", 390)))
        self.assertTrue(all(not f["known"] for f in self.findings("/index.html", 1440)))  # not probed in the baseline
        self.assertIn("U5 contrast: 1 new, 1 known", run.stdout)
        self.assertIn('/index.html @390 html > body > p.faint "Too faint to read"', run.stdout)
        self.assertEqual(sum(line.endswith("(known)") for line in run.stdout.splitlines()), len(self.findings("/index.html", 390)))

    def states(self, *states):
        path = os.path.join(self.out, "states.json")
        with open(path, "w", encoding="utf-8") as f:
            json.dump(list(states), f)
        return path

    def result(self, name, width=390):
        with open(os.path.join(self.out, "probe.json"), encoding="utf-8") as f:
            data = json.load(f)
        return next(r for r in data["results"] if r.get("state") == name and r["width"] == width)

    def test_a_state_behind_an_action_or_a_failed_request_is_reached_measured_and_shot(self):
        path = self.states(
            {"name": "saved", "page": "/states.html", "steps": [{"fill": "#name", "value": "Ada"}, {"click": "#save"}], "wait": "#note"},
            {"name": "invalid", "page": "/states.html", "steps": [{"click": "text=Save"}], "wait": "#note"},
            {"name": "error", "page": "/states.html", "fail": ["**/data.json"], "wait": "#failed"},
            {"name": "none", "page": "/states.html", "respond": {"**/data.json": {"json": []}}, "wait": "#none"},
            {"name": "down", "page": "/states.html", "respond": {"**/data.json": {"status": 500}}, "wait": "#failed"})
        run = probe(self.out, "--pages", "/states.html", "--widths", "390,1440", "--states", path)
        self.assertEqual(run.returncode, 0, run.stdout + run.stderr)
        self.assertIn("probed 12 loads", run.stdout)
        for name in ("saved", "invalid", "error", "none", "down"):
            r = self.result(name)
            self.assertTrue(r["reached"], r)
            self.assertEqual(r["shot"], "states-html-%s-390.png" % name)
            self.assertTrue(os.path.getsize(os.path.join(self.out, r["shot"])) > 0)
            self.assertIn("STATE %s /states.html @1440: reached, states-html-%s-1440.png" % (name, name), run.stdout)
        # the page as loaded is clean; the faint text exists only after the action
        self.assertEqual(self.findings("/states.html", 390), [])
        self.assertEqual([(f["check"], f["text"]) for f in self.result("invalid")["findings"]], [("U5", "A name is needed")])
        self.assertIn('U5 /states.html [invalid] @390', run.stdout)
        # a request the state fails or answers on purpose is not an error of the page
        for name in ("saved", "error", "none", "down"):
            self.assertEqual(self.result(name)["findings"], [], name)

    def test_a_state_that_cannot_be_reached_says_why_and_is_not_measured(self):
        path = self.states(
            {"name": "gone", "page": "/states.html", "steps": [{"click": "#no-such-button"}]},
            {"name": "silent", "page": "/states.html", "steps": [{"click": "#save"}], "wait": "#never"},
            {"name": "unasked", "page": "/states.html", "fail": ["**/other.json"]})
        run = probe(self.out, "--pages", "/states.html", "--widths", "390", "--states", path)
        self.assertEqual(run.returncode, 0, run.stdout + run.stderr)
        for name, why in (("gone", "step 1"), ("silent", "nothing visible matches #never"), ("unasked", "no request matched **/other.json")):
            r = self.result(name)
            self.assertFalse(r["reached"])
            self.assertIn(why, r["why"])
            self.assertEqual(r["findings"], [])
            self.assertTrue(os.path.exists(os.path.join(self.out, r["shot"])))
            self.assertIn("STATE %s /states.html @390: NOT REACHED: " % name, run.stdout)

    def test_a_finding_of_a_state_is_known_only_when_the_baseline_saw_that_state(self):
        path = self.states({"name": "invalid", "page": "/states.html", "steps": [{"click": "#save"}], "wait": "#note"})
        base = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, base, True)
        self.assertEqual(probe(base, "--pages", "/states.html", "--widths", "390", "--states", path, "--no-shots").returncode, 0)
        run = probe(self.out, "--pages", "/states.html", "--widths", "390", "--states", path, "--baseline", os.path.join(base, "probe.json"))
        self.assertEqual([f["known"] for f in self.result("invalid")["findings"]], [True])
        other = self.states({"name": "again", "page": "/states.html", "steps": [{"click": "#save"}], "wait": "#note"})
        run = probe(self.out, "--pages", "/states.html", "--widths", "390", "--states", other, "--baseline", os.path.join(base, "probe.json"))
        self.assertEqual(run.returncode, 0, run.stdout + run.stderr)
        self.assertEqual([f["known"] for f in self.result("again")["findings"]], [False])

    def test_a_states_file_with_a_mistake_is_a_usage_error(self):
        for bad in ({"name": "x y", "page": "/"}, {"name": "x"}, {"name": "x", "page": "/", "steps": [{"tap": "#a"}]},
                    {"name": "x", "page": "/"}, {"name": "x", "page": "/", "steps": [{"click": "#a"}], "when": 1}):
            run = probe(self.out, "--states", self.states(bad), serve=False)
            self.assertEqual(run.returncode, 2, run.stdout + run.stderr)
            self.assertIn("--states", run.stderr)

    def test_it_refuses_a_port_something_else_is_already_serving(self):
        port = free_port()
        other = subprocess.Popen(["python3", "-m", "http.server", str(port), "--bind", "127.0.0.1"], cwd=PAGES,
                                 stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        self.addCleanup(other.wait)
        self.addCleanup(other.terminate)
        for _ in range(50):
            with socket.socket() as s:
                if s.connect_ex(("127.0.0.1", port)) == 0:
                    break
        run = probe(self.out, "--pages", "/clean.html", port=port)
        self.assertEqual(run.returncode, 4, run.stdout + run.stderr)
        self.assertIn("NO-SERVE", run.stdout)

    def test_an_app_that_never_comes_up_is_reported_not_probed(self):
        port = free_port()
        run = subprocess.run(["node", PROBE, "--cwd", PAGES, "--url", "http://127.0.0.1:%d" % port, "--out", self.out,
                              "--serve", "sleep 30", "--timeout", "2"], capture_output=True, text=True, timeout=60)
        self.assertEqual(run.returncode, 4, run.stdout + run.stderr)
        self.assertFalse(os.path.exists(os.path.join(self.out, "probe.json")))


class NoBrowserTests(unittest.TestCase):
    @unittest.skipUnless(shutil.which("node"), "node is not available")
    def test_without_playwright_it_says_so_and_exits_3(self):
        with tempfile.TemporaryDirectory() as d:
            env = {k: v for k, v in os.environ.items() if k != "NODE_PATH"}
            run = subprocess.run(["node", PROBE, "--cwd", d, "--url", "http://127.0.0.1:9", "--out", d],
                                 capture_output=True, text=True, timeout=60, env=env, cwd=d)
        if run.returncode == 0 or "NO-BROWSER" not in run.stdout:
            self.skipTest("a Playwright is installed where node finds it without NODE_PATH")
        self.assertEqual(run.returncode, 3)


if __name__ == "__main__":
    unittest.main()
