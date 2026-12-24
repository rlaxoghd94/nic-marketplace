#!/usr/bin/env python3
"""Rebuild ui/mock/*.json, so that ui/index.html?mock=1 shows what the server would send: the test fixtures copied
to a scratch home, given real git repositories (tests/repos.py), and read by the server with the tests' rex
double. Run it after the shape of /api/state or of the changes changes: python3 tests/make_mock.py"""
import calendar
import json
import os
import shutil
import sys
import tempfile
import time

dash = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, dash)
sys.path.insert(0, os.path.join(dash, "tests"))
import repos, server, test_server as T

tmp = tempfile.mkdtemp()
home = os.path.join(tmp, "home")
shutil.copytree(T.HOME, home)
repos.build(home)
fake = T.FakeRex()
fake.captures[T.B4] = T.PERMISSION_CAPTURE
now = calendar.timegm(time.strptime("2026-12-14T14:02:11Z", "%Y-%m-%dT%H:%M:%SZ"))
rex = server.Rex(runner=fake)
rex.asked[T.B4] = ("Do you want to proceed?", now - 4 * 60)  # as if the server had watched it ask for four minutes
state = server.build_state(home, rex, now)
state["generated_at"] = "2026-12-14T14:02:11Z"
labels = {T.ORCH: "orchestrator · search-facets", T.B3: "t3-implementer", T.B4: "t4-implementer"}
for b in state["rex"]["blocks"]:
    b["label"] = labels.get(b["id"], b["label"])
for t in state["topics"]:
    t.pop("stalled_since", None)
    t["waiting"] = [w for w in t["waiting"] if w["kind"] != "stalled"]
state["waiting"] = [w for w in state["waiting"] if w["kind"] != "stalled"]
mock = os.path.join(dash, "ui", "mock")
for f in os.listdir(mock):
    os.remove(os.path.join(mock, f))


def dump(name, obj):
    # The scratch home's path must not reach the sample: it differs on every run.
    text = json.dumps(obj, indent=1, ensure_ascii=False).replace(os.path.realpath(home), "/home/you/shop")
    with open(os.path.join(mock, name), "w", encoding="utf-8") as f:
        f.write(text.replace(home, "/home/you/shop") + "\n")


dump("state.json", state)
factory = os.path.join(home, ".the-factory")
for name in server.topic_names(factory):
    attempts = [n for n, _ in server.attempt_files(os.path.join(factory, name))]
    for n, path in server.attempt_files(os.path.join(factory, name)):
        text = server.read(path)
        dump(f"attempt-{name}-{n}.json", dict({"topic": name, "n": n}, **server.parse_attempt(text), markdown=text))
    for n in attempts + [None]:
        changes = server.topic_changes(home, factory, name, n)
        if n is None and not any(r["files"] for r in changes["repos"]):
            continue  # nothing merged yet: the page has no live changes to show
        tag = "live" if n is None else n
        dump(f"changes-{name}-{tag}.json", changes)
        diffs = {}
        for r in changes["repos"]:
            for f in r["files"]:
                text, cut = server.file_diff(home, factory, name, r["repo"], f["path"], n)
                diffs[r["repo"] + "\t" + f["path"]] = {"diff": text, "cut": bool(cut)}
        dump(f"diff-{name}-{tag}.json", diffs)
shutil.rmtree(tmp)
print(sorted(os.listdir(mock)))
print([(t["name"], t["phase"], t["progress"], [w["kind"] for w in t["waiting"]]) for t in state["topics"]])
