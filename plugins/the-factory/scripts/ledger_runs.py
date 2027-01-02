"""What came of a run of a card: the `return`, `gate`, `merge` and `verify` commands of ledger.py.

Not a command of its own. ledger.py calls run(core, command, home, topic, args) and exits with what it returns;
`core` is that module, and its docstring says what it offers.

return: copies the work file and the brief to runs/<card>/<run>/ and moves the card by what the work file says.
gate:   runs `check.py task` and records its answer. Exit 3 when it failed.
merge:  an implementation task is done: its gate passed in this run and the commit is on the topic branch.
verify: gives every done implementation task the verdicts of its own ACs.

check.py and git run before the topic is locked. Inside the lock the card is looked at again, because another command
may have moved it in the meantime.
"""
import os
import subprocess
import sys
from pathlib import Path

import await_work
import check

CHECK = os.path.join(os.path.dirname(os.path.abspath(__file__)), "check.py")
NO_RESULT = "작업 파일 없음"
UNFINISHED = ("BLOCKED", "PARTIAL")     # a status that ends a run without a result to accept
FAILURES_BEFORE_FAILED = 2              # the next failure of an implementation task is `failed`


def run(core, command, home, topic, args):
    return {"return": do_return, "gate": do_gate, "merge": do_merge, "verify": do_verify}[command](
        core, home, topic, args)


# ---------- shared ----------

def run_check(core, home, topic, *args):
    """(passed, lines) of a gate of check.py. Refused when check.py gave no answer: that says nothing about the work."""
    out = subprocess.run([sys.executable, "-B", CHECK, os.path.abspath(home), topic] + list(args),
                         capture_output=True, encoding="utf-8", errors="replace",
                         env=dict(os.environ, PYTHONIOENCODING="utf-8"))
    lines = out.stdout.splitlines()
    if out.returncode not in (0, 1) or not lines:
        core.refuse("check.py gave no answer (exit %d): %s"
                    % (out.returncode, (out.stderr.strip().splitlines() or ["no output"])[-1]))
    return out.returncode == 0, lines


def this_run(core, home, topic, card):
    """The events of the card since its last `started`. A card that was running when its topic was migrated has none."""
    events = [e for e in core.read_events(home, topic) if e["card"] == card]
    starts = [i for i, e in enumerate(events) if e["event"] == "started"]
    return events[starts[-1]:] if starts else events


def same_run(core, view, before):
    """Refuse when the card went on to another run while check.py was working."""
    if view.card(before["id"])["runs"] != before["runs"]:
        core.refuse("%s was started again in the meantime; nothing recorded" % before["id"])


def failure(c):
    return "failed" if c["kind"] == "task" and c["problems"] >= FAILURES_BEFORE_FAILED else "problem"


def repository(home, topic, view, repo):
    """(path, topic branch) of a repository, each None when PROJECT.md or STATE.md does not give it."""
    path = check.Topic(home, topic).paths().get(repo)
    branch = view.repos.get(repo, {}).get("branch")
    return (os.path.join(os.path.abspath(home), path) if path else None,
            None if check.blank(branch) else branch.strip("`"))


# ---------- return ----------

def read_run(core, work, brief):
    """({name: bytes} to keep, text of this run's work file or None). A file no newer than the brief is an older run's."""
    keep = {}
    if brief is not None:
        if not os.path.isfile(brief):
            core.refuse("no brief file at %s" % brief)
        keep[os.path.basename(brief)] = Path(brief).read_bytes()
    if not os.path.isfile(work) or (
            brief is not None and os.stat(work).st_mtime_ns <= os.stat(brief).st_mtime_ns):
        return keep, None
    name = os.path.basename(work)
    if name in keep:
        core.refuse("the work file and the brief have the same name, %s; both are kept in one folder" % name)
    keep[name] = Path(work).read_bytes()
    return keep, keep[name].decode("utf-8", "replace")


def unclean(home, topic, view, repo):
    """Why the working tree of the topic branch cannot be called clean, or ''."""
    path, branch = repository(home, topic, view, repo)
    if not path or not branch:
        return "no path or no topic branch for repository %s" % (repo or "(none)")
    tree = check.checkout_of(path, branch)
    if tree is None:
        return "%s is not checked out anywhere in %s" % (branch, path)
    status = check.git_out(tree, "status", "--porcelain")
    if status is None:
        return "git status does not answer in %s" % tree
    return "uncommitted changes in %s: %s" % (tree, status.splitlines()[0]) if status.strip() else ""


def judge(core, home, topic, view, c, status, work):
    """Why the result of this run is not accepted, or ''."""
    role = c["role"]
    if role in ("verifier", "ui-reviewer"):
        gate = ("verify", "--verifier", os.path.abspath(work)) if role == "verifier" else ("ui",)
        passed, lines = run_check(core, home, topic, *gate)
        return "" if passed else lines[0]
    if not status:
        return "the work file has no STATUS"
    if status in UNFINISHED or status not in await_work.TERMINAL.get(role, ("DONE",)):
        return "STATUS is %s" % status
    return unclean(home, topic, view, c["repo"]) if role == "simplifier" else ""


def do_return(core, home, topic, args):
    view = core.load(home, topic)
    c = view.card(args.card)
    view.check("returned", args.card, c["state"])
    keep, text = read_run(core, args.work, args.brief)
    status = (check.status_of(text) or "") if text is not None else ""
    reason = NO_RESULT if text is None else judge(core, home, topic, view, c, status, args.work)
    copy = "runs/%s/%d" % (args.card, c["runs"]) if keep else ""

    def decide(view):
        same_run(core, view, c)
        now = view.card(args.card)
        if text is None:
            to = "ready"
        elif reason:
            to = failure(now)
        else:
            to = "done" if now["kind"] == "process" else None
        view.add("returned", args.card, to, reason=reason, run=now["runs"], status=status, copy=copy)
        # Still before the event is written: a copy that fails leaves no event that names it.
        if copy:
            folder = os.path.join(core.topic_dir(home, topic), copy)
            os.makedirs(folder, exist_ok=True)
            for name, data in keep.items():
                with open(os.path.join(folder, name), "wb") as f:
                    f.write(data)
    print(args.card, core.record(home, topic, decide).card(args.card)["state"])
    return 0


# ---------- gate, merge ----------

def do_gate(core, home, topic, args):
    def ready_for_gate(view):
        view.check("gate", args.card, view.card(args.card)["state"])
        if not any(e["event"] == "returned" and e["status"] == "DONE"
                   for e in this_run(core, home, topic, args.card)):
            core.refuse("%s has not returned DONE since it was started; record its return first" % args.card)

    view = core.load(home, topic)
    ready_for_gate(view)
    before = view.card(args.card)
    passed, lines = run_check(core, home, topic, "task", args.card, "--since", args.since,
                              *(["--fix"] if args.fix else []))

    def decide(view):
        same_run(core, view, before)
        ready_for_gate(view)
        view.add("gate", args.card, None if passed else failure(view.card(args.card)), passed=passed, lines=lines,
                 since=args.since)
    state = core.record(home, topic, decide).card(args.card)["state"]
    print("\n".join(lines))
    print(args.card, state)
    return 0 if passed else 3


def do_merge(core, home, topic, args):
    view = core.load(home, topic)
    c = view.card(args.card)
    view.check("merged", args.card, "done")
    path, branch = repository(home, topic, view, c["repo"])
    if not path or not branch:
        core.refuse("no path in PROJECT.md or no topic branch in STATE.md for repository %s" % c["repo"])
    commit = (check.git_out(path, "rev-parse", "--verify", "--quiet", args.commit + "^{commit}") or "").strip()
    if not commit:
        core.refuse("%s is not a commit of %s" % (args.commit, c["repo"]))
    if check.git_out(path, "merge-base", "--is-ancestor", commit, "refs/heads/" + branch) is None:
        core.refuse("%s is not on %s" % (args.commit, branch))

    def decide(view):
        view.check("merged", args.card, "done")
        if not any(e["event"] == "gate" and e["passed"] for e in this_run(core, home, topic, args.card)):
            core.refuse("%s has no passed gate since it was started" % args.card)
        view.add("merged", args.card, "done", commit=commit)
    core.record(home, topic, decide)
    return 0


# ---------- verify ----------

def do_verify(core, home, topic, args):
    passed, lines = run_check(core, home, topic, "verify", "--verifier", os.path.abspath(args.work))
    if not passed:
        core.refuse(lines[0])
    # The gate holds: every AC of the spec has exactly one row with a valid verdict.
    verdicts = {ac: check.verdict_of(cell) for ac, _, cell, _ in check.ac_rows(check.read(args.work))}

    def decide(view):
        attempt, fix_round = view.rounds()
        for card, c in view.cards.items():
            if c["kind"] != "task" or c["state"] != "done" or \
                    any((e["attempt"], e["fix_round"]) == (attempt, fix_round) for e in c["verified"]):
                continue
            own = {ac: v for ac, v in verdicts.items() if ac in c["reqs"] or ac.split("-AC")[0] in c["reqs"]}
            if own:
                view.add("verified", card, attempt=attempt, fix_round=fix_round, verdicts=own)
    core.record(home, topic, decide)
    return 0
