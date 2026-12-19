#!/usr/bin/env python3
"""Rebuild ui/mock/*.json from the test fixtures, with the tests' rex double, so that ui/index.html?mock=1 shows
what the server would send. Run it after the shape of /api/state changes: python3 tests/make_mock.py"""
import calendar
import json
import os
import sys
import time

dash = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, dash)
import server, test_server as T
home = T.HOME
rex = T.FakeRex()
rex.captures[T.B4] = T.PERMISSION_CAPTURE
now = calendar.timegm(time.strptime("2026-12-14T14:02:11Z", "%Y-%m-%dT%H:%M:%SZ"))
state = server.build_state(home, server.Rex(runner=rex), now)
state["generated_at"] = "2026-12-14T14:02:11Z"
state["home"] = "/home/you/shop"
labels = {T.ORCH: "orchestrator · search-facets", T.B3: "t3-implementer", T.B4: "t4-implementer"}
for b in state["rex"]["blocks"]:
    b["label"] = labels.get(b["id"], b["label"])
for t in state["topics"]:
    t.pop("check", None); t.pop("stalled_since", None)
state["waiting"] = [w for w in state["waiting"] if w["kind"] != "stalled"]
for t in state["topics"]:
    t["waiting"] = [w for w in t["waiting"] if w["kind"] != "stalled"]
mock = os.path.join(dash, "ui", "mock")
for f in os.listdir(mock):
    os.remove(os.path.join(mock, f))
json.dump(state, open(os.path.join(mock, "state.json"), "w"), indent=1, ensure_ascii=False)
factory = os.path.join(home, ".the-factory")
for name in server.topic_names(factory):
    for n, path in server.attempt_files(os.path.join(factory, name)):
        text = server.read(path)
        json.dump(dict({"topic": name, "n": n}, **server.parse_attempt(text), markdown=text),
                  open(os.path.join(mock, f"attempt-{name}-{n}.json"), "w"), indent=1, ensure_ascii=False)
print(os.listdir(mock), [ (t["name"], t["phase"], t["progress"], [w["kind"] for w in t["waiting"]]) for t in state["topics"]])
