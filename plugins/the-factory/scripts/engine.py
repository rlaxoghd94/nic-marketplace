"""Bottom-up journal. A queue freezes the dependency references of one parallel wave."""

from datetime import datetime, timezone
import secrets
import sys

import checks
import discovery
import graph
from messages import say
import parallel
import render
from protocol import UNREVIEWED, current, given_up_reason, record, save
from storage import VERSION, digest, local, old_records, read, read_state, remove_old_records, require, write
from usage import PRICES


def estimate(bundles, dirty):
    # Deliberately a range and an explicit planning assumption, not billing.
    model = next(name for name in PRICES if name.startswith("claude-sonnet-"))
    price_in, price_out = PRICES[model][0], PRICES[model][-1]
    tokens = sum((bundles[k]["bytes"] + 2) // 3 + 1100 + 300 * len(bundles[k]["deps"]) for k in dirty)
    upper_tokens = tokens + len(dirty) * 6000  # Allow for each reviewer session's initial context.
    output = len(dirty) * 1200
    return {
        "input_tokens": tokens,
        "output_tokens": output,
        "usd_estimate": [
            round((tokens * price_in + output * price_out) / 1e6, 2),
            round(2 * (upper_tokens * price_in + output * price_out) / 1e6, 2),
        ],
        "model": model,
        "assumption": say("estimate_assumption", model=model, price_in=f"{price_in:g}", price_out=f"{price_out:g}"),
    }


def describe(state, bundles):
    gone = parallel.given_up(state, "review")
    dirty = [
        k for k, b in bundles.items() if k not in gone and current(state, k).get("fingerprint") != b["fingerprint"]
    ]
    return {
        "run": state["run"],
        "status": state["status"],
        "first": not state["latest"],
        "files": len({p["path"] for b in bundles.values() for p in b["parts"]}),
        "bundles": len(bundles),
        "layers": 1 + max(b["layer"] for b in bundles.values()),
        "reviews": len(dirty),
        "generic_files": sum(f["kind"] == "generic" for f in read("map.json")["files"].values()),
        "links": sum(len(b["deps"]) for b in bundles.values()),
        "estimate": estimate(bundles, dirty),
    }


def tell(key, paths):
    """One line for the human about `paths`, if there are any."""
    if paths:
        print(f"Health Keeper · {say(key)}: {', '.join(paths)}", file=sys.stderr)


def plan():
    result = prepare()
    snapshot = read("state.json")["snapshot"]
    old = old_records()
    tell("old_records", old)
    new = discovery.untracked(read("map.json")["files"])
    return {
        "unchanged": False,
        **result,
        "snapshot": snapshot,
        "records": str(local(".")),
        "old_records": old,
        "untracked": {"count": len(new), "names": new[:10]},
    }


def prepare():
    old = read_state()
    mapping = discovery.discover()
    snapshot = digest(mapping)
    finished = old and old["status"] == "complete"
    # What the last check gave up is due again even when no file changed.
    if old and snapshot == old["snapshot"] and not (finished and read(f"runs/{old['latest']}.json")["unreviewed"]):
        if finished:
            return {
                **render.report(old),
                "unchanged": True,
                "tasks": [],
                "reviewed": 0,
                "connections": 0,
                "challenged": 0,
            }
        return describe(old, load_graph(old)["bundles"])
    cache = read("graph.json", {}).get("facts", {}) if old else {}
    built = graph.build(mapping, cache)
    keys = set(built["bundles"])
    latest = old.get("latest")
    refs = read(f"runs/{latest}.json")["records"] if latest else {}
    # A paused run can contain a newer, already validated answer than the published run.
    for k, ref in old.get("records", {}).items():
        if k in keys and record(k, ref)["fingerprint"] == built["bundles"][k]["fingerprint"]:
            refs[k] = ref
    run = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ-") + secrets.token_hex(4)
    state = {
        "version": VERSION,
        "run": run,
        "snapshot": snapshot,
        "latest": latest,
        "status": "planned",
        "records": {k: v for k, v in refs.items() if k in keys},
        "parallelism": {},
        "events": [],
        "queue": {},
        "abandoned": [],
        "wave": 0,
    }
    write("map.json", {**mapping, "snapshot": snapshot})
    write("graph.json", {**built, "snapshot": snapshot})
    write("state.json", state)
    return describe(state, built["bundles"])


def load_graph(state):
    built = read("graph.json")
    require(built["snapshot"] == state["snapshot"], say("graph_changed"))
    return built


def start(state, run):
    require(state["run"] == run and state["status"] in ("planned", "running"), say("cannot_start"))
    mapping = read("map.json")
    require(mapping["snapshot"] == state["snapshot"], say("map_mismatch"))
    history = []
    if state["status"] == "running":
        previous = read("tools.json")
        require(
            previous["run"] == run
            and any(r["status"] in ("blocked", "failed", "skipped") for r in previous["results"]),
            say("no_tool_to_rerun"),
        )
        history = [*previous.get("attempts", []), previous["results"]]
    results = checks.collect(mapping, run)
    write("tools.json", {"run": run, "results": results, "attempts": history})
    removed = remove_old_records()  # before the state: a start that fails here can be repeated
    tell("removed_old", removed)
    state["status"] = "running"
    write("state.json", state)
    return {"run": run, "status": "running", "tools": [r["status"] for r in results], "removed": removed}


def outdated(check, contract, sites):
    """Whether the link was not checked as it is now. `contract` is None when there is none to compare with."""
    return not check or check["sites"] != sites or (contract is not None and check["contract"] != contract)


def wave(bundles, records, state):
    """Only propagate the contracts actually observed by the caller."""
    unreviewed, unconnected, unchallenged = (
        parallel.given_up(state, mode) for mode in ("review", "connect", "challenge")
    )
    refs = {**state["records"], **dict.fromkeys(unreviewed, UNREVIEWED)}
    levels = {}
    for k, b in bundles.items():
        levels.setdefault(b["layer"], []).append(k)
    for level in sorted(levels):
        keys = [k for k in levels[level] if k not in unreviewed]
        dirty = [k for k in keys if records[k].get("fingerprint") != bundles[k]["fingerprint"]]
        if dirty:
            # SCC peers do not have their new summaries yet.
            return [
                ("review", k, {d: refs[d] for d in bundles[k]["deps"] if bundles[d]["layer"] < level}) for k in dirty
            ]
        tasks = []
        for k in keys:
            if k in unconnected:
                continue
            before = records[k]["checks"]
            now = bundles[k]["deps"]
            changed = {
                d: refs[d]
                for d, sites in now.items()
                if outdated(before.get(d), None if d in unreviewed else records[d]["contract"], sites)
            }
            changed.update({d: None for d in sorted(before.keys() - now.keys())})
            if changed:
                tasks.append(("connect", k, changed))
        if tasks:
            return tasks
    return [
        ("challenge", k, {d: refs[d] for d in bundles[k]["deps"]})
        for k, rec in records.items()
        if k not in unreviewed | unchallenged and any("verdict" not in i for i in rec["issues"])
    ]


def advance(state, *, slots=1, sample=None):
    if state["status"] == "complete":
        return render.report(state)
    require(state["status"] == "running", say("not_started"))
    parallel.reclaim(state)
    if not state["queue"]:
        built = load_graph(state)
        bundles = built["bundles"]
        records = {key: current(state, key) for key in bundles}
        tasks = wave(bundles, records, state)
        if not tasks:
            return publish(state, built, records)
        state["wave"] += 1
        for mode, key, refs in tasks:
            job = {"mode": mode, "bundle": key, "area": bundles[key]["area"], "refs": refs}
            if mode == "connect":
                signature = digest(
                    [
                        key,
                        records[key]["contract"],
                        {d: records[d].get("contract") if ref else None for d, ref in refs.items()},
                    ]
                )
                prior = state.setdefault("connections", [])
                require(signature not in prior, say("no_convergence"))
                prior.append(signature)
            task = digest([state["run"], state["wave"], job])[:14]
            state["queue"][task] = job
    return parallel.dispatch(state, slots, sample)


def publish(state, built, records):
    require(digest(discovery.discover()) == state["snapshot"], say("changed_during_check"))
    mapping, tools = read("map.json"), read("tools.json")
    require(tools["run"] == state["run"] and mapping["snapshot"] == state["snapshot"], say("journal_mismatch"))
    for key in parallel.given_up(state, "challenge"):
        for item in records[key]["issues"]:
            item.setdefault(
                "verdict", {"decision": "uncertain", "reason": given_up_reason("challenge"), "agent": None}
            )
        save(state, key, records[key])
    bundles, unreviewed = built["bundles"], parallel.given_up(state, "review")
    issues, unverified, rejected = [], [], 0
    notes = list(mapping["notes"])
    links = 0
    seen = set()
    # A bundle left unreviewed keeps the findings of its last review, so that none passes for resolved. It comes
    # last: a file that moved to another bundle has its findings there.
    for key, rec in sorted(records.items(), key=lambda pair: pair[0] in unreviewed):
        for item in rec.get("issues", []):
            if key in unreviewed and item["id"] in seen:
                continue
            seen.add(item["id"])
            result = item["verdict"]["decision"]
            if result == "confirm":
                issues.append({**item, "area": rec["area"]})
            elif result == "uncertain":
                unverified.append(item["id"])
            else:
                rejected += 1
        if key in unreviewed:
            continue
        for dep, sites in bundles[key]["deps"].items():
            check = rec["checks"].get(dep)
            if dep in unreviewed:
                reason = given_up_reason("review")
            elif outdated(check, records[dep]["contract"], sites):
                reason = given_up_reason("connect")
            elif check["status"] == "verified":
                links += 1
                continue
            else:
                reason = check["reason"]
            notes.append(f"{rec['area']} → {bundles[dep]['area']} · {reason}")
    require(len({i["id"] for i in issues}) == len(issues), say("duplicate_across_bundles"))
    run = {
        "id": state["run"],
        "previous": state["latest"],
        "project": local(".").name,
        "finished": datetime.now().astimezone().isoformat(timespec="seconds"),
        "records": state["records"],
        "events": state["events"],
        "parallelism": state.get("parallelism", {}),
        "snapshot": state["snapshot"],
        "coverage": [
            {
                "key": k,
                "area": b["area"],
                "layer": b["layer"],
                "files": [p["path"] for p in b["parts"]],
                "deps": list(b["deps"]),
            }
            for k, b in bundles.items()
        ],
        "files": len(mapping["files"]),
        "checked": links,
        "cycles": built["cycles"],
        "notes": notes,
        "tools": tools["results"],
        "issues": issues,
        "rejected": rejected,
        "unverified": unverified,
        "unreviewed": [a for a in state["abandoned"] if a["mode"] != "challenge"],
        "excluded": mapping["excluded"],
        "entries": mapping["entries"],
        "ignored": read("ignored.json", {"items": {}})["items"],
    }
    write(f"runs/{state['run']}.json", run)
    state.update(latest=state["run"], status="complete")
    write("state.json", state)
    return render.report(state)


def disposition(state, key, reason):
    key = key.upper()
    items = read("ignored.json", {"items": {}})["items"]
    if reason is None:
        require(key in items, say("not_ignored"))
        del items[key]
    else:
        require(reason.strip(), say("reason_required"))
        run = read(f"runs/{state['latest']}.json")
        require(any(i["id"] == key for i in run["issues"]), say("not_in_last_check"))
        items[key] = reason.strip()
    write("ignored.json", {"items": items})
    return {**render.report(state), "id": key, "ignored": reason is not None}
