"""Packets are untrusted data. The coordinator, not a worker, commits results."""

import json
import re

import messages
from messages import say
from parallel import assigned
from storage import digest, local, read, require, source, write

SEVERITIES = ("critical", "high", "medium", "low")
UNREVIEWED = "unreviewed"  # in place of a record's ref: the review of that bundle was given up
PART_CHARS = 20_000  # one output of `show`, newlines included: what a reviewer's Bash tool returns uncut


def record(key, ref):
    data = read(f"bundles/{key}/{ref}.json")
    require(digest(data) == ref, say("bad_record_digest", key=key))
    return data


def current(state, key):
    ref = state["records"].get(key)
    return record(key, ref) if ref else {}


def save(state, key, rec):
    """Store the record as the current one of the bundle and return its ref."""
    rec.update(version=state["version"])
    ref = digest(rec)
    write(f"bundles/{key}/{ref}.json", rec)
    state["records"][key] = ref
    return ref


def given_up_reason(mode):
    """The reason the script writes where no reviewer gave one, by the mode of the task given up."""
    return say(f"given_up_{mode}")


def contract(summary):
    return digest({k: " ".join(v.split()) for k, v in summary.items()})


def packet(state, graph, task):
    job = assigned(state, task)
    key = job["bundle"]
    bundle = graph["bundles"][key]
    old = current(state, key)
    body = {
        "task": task,
        "mode": job["mode"],
        "area": bundle["area"],
        "bundle": key,
        "previous_summary": old.get("summary"),
        "imports": {},
        "source": [],
    }
    for dep, ref in job["refs"].items():
        if ref == UNREVIEWED:
            body["imports"][dep] = {"unreviewed": True}
        elif ref:
            rec = record(dep, ref)
            body["imports"][dep] = {
                "area": rec["area"],
                "overview": rec["overview"],
                "summary": rec["summary"],
                "sites": bundle["deps"][dep],
            }
        else:
            body["imports"][dep] = {"removed": True}
    if job["mode"] == "challenge":
        body["candidates"] = [v for v in old["issues"] if "verdict" not in v]
    else:
        body["prior_keys"] = [{k: issue[k] for k in ("path", "symbol", "rule")} for issue in old.get("issues", [])]
    for part in bundle["parts"]:
        path, lo, hi = part["path"], part["first"], part["last"]
        lines = source(path).decode("utf-8-sig", "replace").splitlines()[lo - 1 : hi]
        require(digest("\n".join(lines).encode()) == part["hash"], say("file_changed", path=path))
        body["source"].append({"path": path, "first": lo, "last": hi, "text": lines})
    body["receipt"] = digest([state["run"], body])[:16]
    return body


def shape(obj, keys):
    require(isinstance(obj, dict) and set(obj) == set(keys), say("required_keys", keys=", ".join(keys)))


def nonempty(*values):
    require(all(isinstance(v, str) and v.strip() and "\x00" not in v for v in values), say("nonempty_required"))


def validate(body, data):
    require(isinstance(data, dict) and data.get("receipt") == body["receipt"], say("bad_receipt"))
    if body["mode"] == "challenge":
        shape(data, ["receipt", "verdicts"])
        shape(data["verdicts"], [i["id"] for i in body["candidates"]])
        for item in data["verdicts"].values():
            shape(item, ["decision", "reason"])
            nonempty(item["reason"])
            require(item["decision"] in ("confirm", "reject", "uncertain"), say("bad_decision"))
        return
    shape(data, ["receipt", "overview", "summary", "checks", "issues"])
    nonempty(data["overview"])
    require(isinstance(data["summary"], dict), say("bad_summary"))
    for name, text in data["summary"].items():
        nonempty(name, text)
    shape(data["checks"], body["imports"])
    for result in data["checks"].values():
        shape(result, ["status", "reason"])
        require(result["status"] in ("verified", "uncertain"), say("bad_link_status"))
        nonempty(result["reason"])
    require(isinstance(data["issues"], list), say("issues_not_list"))
    seen = set()
    for i in data["issues"]:
        shape(i, ["path", "line", "symbol", "rule", "severity", "title", "evidence", "impact", "fix", "test", "dep"])
        nonempty(*(v for k, v in i.items() if k not in ("line", "dep")))
        require(i["severity"] in SEVERITIES, say("bad_severity"))
        require(re.fullmatch(r"[a-z][a-z0-9-]*", i["rule"]), say("bad_rule"))
        require(
            i["dep"] in body["imports"] or (i["dep"] is None and body["mode"] == "review"),
            say("foreign_issue"),
        )
        require(
            type(i["line"]) is int
            and any(s["path"] == i["path"] and s["first"] <= i["line"] <= s["last"] for s in body["source"]),
            say("issue_out_of_scope"),
        )
        identity = identifier(i)
        require(identity not in seen, say("duplicate_issue", id=identity))
        seen.add(identity)


def identifier(issue):
    return "HK-" + digest([issue[k] for k in ("path", "symbol", "rule")])[:10].upper()


def review_input(body):
    """(record, the FILE record it belongs to or None) for every line of the input, in order."""
    for k, v in body.items():
        if k not in ("source", "receipt"):
            yield f"{k} {json.dumps(v, ensure_ascii=False)}", None
        if k == "mode":  # not in the packet: changing it must not void a receipt
            yield f"language {json.dumps(messages.LANGUAGE)}", None
    # JSON-quote source lines so code cannot inject control sequences into the terminal.
    for src in body["source"]:
        file = f"FILE {json.dumps(src['path'], ensure_ascii=False)} {src['first']} {src['last']}"
        yield file, None
        for pos, line in enumerate(src["text"], src["first"]):
            yield f"{pos} {json.dumps(line, ensure_ascii=False)}", file
    yield f"receipt {body['receipt']}", None


def split(records):
    """The texts of `show`, each at most PART_CHARS with its last newline. A record too long for one part is cut, and
    each following part goes on with it on a `>> ` line."""
    limit = PART_CHARS - len("part 99999/99999\n")
    parts = [[]]
    room = limit

    def add(line):
        nonlocal room
        parts[-1].append(line)
        room -= len(line) + 1

    def turn(file):
        nonlocal room
        parts.append([])
        room = limit
        if file:
            add(file)

    for record, file in records:
        if len(record) < room:
            add(record)
            continue
        whole = limit - (len(file) + 1 if file else 0)  # the room of a new part
        if len(record) < whole or room < 100:
            turn(file)
        mark = ""
        while len(mark + record) >= room:
            size = room - 1 - len(mark)
            add(mark + record[:size])
            record, mark = record[size:], ">> "
            turn(file)
        add(mark + record)
    return ["\n".join([f"part {n}/{len(parts)}", *lines]) for n, lines in enumerate(parts, 1)]


def show(state, graph, task, part=1):
    body = packet(state, graph, task)
    parts = split(review_input(body))
    require(1 <= part <= len(parts), say("bad_part", count=len(parts)))
    write(f"work/{state['run']}/{task}.read.json", {"receipt": body["receipt"]})
    print(parts[part - 1])


def submit(state, graph, task, data):
    body = packet(state, graph, task)
    path = f"work/{state['run']}/{task}"
    require(not local(path + ".json").exists(), say("already_submitted"))
    require(read(path + ".read.json")["receipt"] == body["receipt"], say("no_show_record"))
    validate(body, data)
    write(path + ".json", {"result": data})
    return {"submitted": task}


def accept(state, graph, task, agent):
    nonempty(agent)
    job = assigned(state, task)
    require(job["lease"].get("agent") == agent, say("wrong_agent"))
    body = packet(state, graph, task)
    key = job["bundle"]
    bundle = graph["bundles"][key]
    mode = job["mode"]
    path = f"work/{state['run']}/{task}"
    require(read(path + ".read.json")["receipt"] == body["receipt"], say("input_changed"))
    res = read(path + ".json")["result"]
    validate(body, res)
    rec = current(state, key)
    if mode == "challenge":
        for issue in rec["issues"]:
            if "verdict" not in issue:
                require(issue["author"] != agent, say("author_cannot_challenge"))
                issue["verdict"] = {**res["verdicts"][issue["id"]], "agent": agent}
    else:
        if mode == "review":
            rec = {
                "area": bundle["area"],
                "fingerprint": bundle["fingerprint"],
                "parts": bundle["parts"],
                "issues": [],
                "checks": {},
                "reviewer": agent,
            }
        rec.update(summary=res["summary"], overview=res["overview"], contract=contract(res["summary"]))
        for dep, ref in job["refs"].items():
            if ref == UNREVIEWED:
                # Without a contract the link counts as changed once the bundle has a record.
                rec["checks"][dep] = {
                    "status": "uncertain",
                    "reason": given_up_reason("review"),
                    "agent": agent,
                    "contract": None,
                    "sites": bundle["deps"][dep],
                }
            elif ref:
                rec["checks"][dep] = {
                    **res["checks"][dep],
                    "agent": agent,
                    "contract": contract(body["imports"][dep]["summary"]),
                    "sites": bundle["deps"][dep],
                }
            else:
                rec["checks"].pop(dep, None)
        rec["issues"] = [i for i in rec["issues"] if i["dep"] not in job["refs"]]
        rec["issues"].extend({**i, "id": identifier(i), "author": agent} for i in res["issues"])
        require(len({i["id"] for i in rec["issues"]}) == len(rec["issues"]), say("id_clash"))
    ref = save(state, key, rec)
    state["events"].append(
        {
            "task": task,
            "bundle": key,
            "area": bundle["area"],
            "mode": mode,
            "layer": bundle["layer"],
            "receipt": body["receipt"],
            "agent": agent,
            "record": ref,
            "allocation": job["lease"]["decision"],
            "deps": list(job["refs"]),
        }
    )
    del state["queue"][task]
    state["slot_freed"] = True
    state["parallelism"]["completed"] = len(state["events"])
    write("state.json", state)
    return {"accepted": task, "remaining": len(state["queue"])}
