#!/usr/bin/env python3
"""Wait until a pane agent's work file says the agent finished.

    python3 await_work.py --work <file> --brief <file> --role <role> --timeout <seconds> [--interval <seconds>]

Finished means both: the work file is newer than the brief (so it was written for this start, not
left by an earlier round), and its first STATUS: line carries a status that ends the role's work.
A file that merely exists, or says STATUS: RUNNING, is not finished.

Exit 0  finished; prints the STATUS line.
Exit 1  timed out: no work file yet, a stale one, or still running.
Exit 2  timed out on a new file with no STATUS line or a status the role cannot return; or a usage error.
"""
import argparse
import os
import re
import sys
import time

# Terminal statuses, as each agents/<role>.md states them in its work-file format.
TERMINAL = {
    "verifier": ("PASS", "FAIL", "INCOMPLETE"),
    "planner": ("DONE", "SPEC-GAP"),
    "implementer": ("DONE", "PARTIAL", "BLOCKED"),
    "test-writer": ("DONE", "PARTIAL", "BLOCKED"),
    "explorer": ("DONE", "PARTIAL"),
    "librarian": ("DONE", "PARTIAL"),
    "simplifier": ("DONE", "PARTIAL"),
    "spec-critic": ("DONE",),
    "designer": ("DONE", "PARTIAL", "BLOCKED"),
    "risk-reviewer": ("DONE",),
    "health-reviewer": ("DONE",),
    "ui-reviewer": ("PASS", "FAIL", "INCOMPLETE"),
}
RUNNING = "RUNNING"


def look(work, brief, role):
    """One look at the work file -> (exit code, text). 0 finished, 1 not yet, 2 malformed."""
    try:
        written = os.stat(work).st_mtime_ns
    except OSError:
        return 1, "no work file yet"
    if written <= os.stat(brief).st_mtime_ns:
        return 1, "work file is older than the brief (stale)"
    try:
        with open(work, encoding="utf-8", errors="replace") as f:
            text = f.read()
    except OSError:
        return 1, "no work file yet"
    m = re.search(r"^STATUS:[ \t]*(.*)$", text, flags=re.M)
    if not m:
        return 2, "work file has no STATUS: line"
    status = " ".join(m.group(1).split())
    if status in TERMINAL[role]:
        return 0, "STATUS: " + status
    if status == RUNNING:
        return 1, "still running" + progress(text, role)
    return 2, "STATUS %r is not a %s status (%s)" % (status, role, " | ".join(TERMINAL[role]))


def progress(text, role):
    """For the verifier: how many AC rows carry a verdict it reached."""
    if role != "verifier":
        return ""
    verdicts = [c[2] for c in (line.strip().strip("|").split("|") for line in text.splitlines()
                               if line.lstrip().startswith("|"))
                if len(c) >= 3 and re.match(r"\s*(PASS|FAIL|UNVERIFIED)\b", c[2])]
    if not verdicts:
        return ""
    settled = sum(1 for v in verdicts if "not reached" not in v)
    return " (%d of %d AC rows settled)" % (settled, len(verdicts))


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    p.add_argument("--work", required=True)
    p.add_argument("--brief", required=True)
    p.add_argument("--role", required=True)
    p.add_argument("--timeout", required=True, type=float)
    p.add_argument("--interval", type=float, default=5)
    a = p.parse_args(argv)          # argparse exits 2 on a usage error
    role = a.role.rsplit(":", 1)[-1]
    if role not in TERMINAL:
        print("unknown role %r; expected one of %s" % (a.role, ", ".join(sorted(TERMINAL))), file=sys.stderr)
        return 2
    if not os.path.isfile(a.brief):
        print("no brief file at %s; write the brief before every start" % a.brief, file=sys.stderr)
        return 2
    deadline = time.monotonic() + a.timeout
    while True:
        try:
            code, text = look(a.work, a.brief, role)
        except OSError as e:
            code, text = 1, "cannot read: %s" % e
        if code == 0:
            print(text)
            return 0
        left = deadline - time.monotonic()
        if left <= 0:
            print(text)
            return code
        time.sleep(max(0.01, min(a.interval, left)))


if __name__ == "__main__":
    sys.exit(main())
