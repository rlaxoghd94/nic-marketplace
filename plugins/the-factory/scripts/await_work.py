#!/usr/bin/env python3
"""Wait until the work files of pane agents say the agents finished.

    python3 await_work.py --work <file> [--work <file> ...] --brief <file> [--brief <file> ...] --role <role>
                          --timeout <seconds> [--interval <seconds>]

Finished means both: the work file is newer than the brief (so it was written for this start, not
left by an earlier round), and its first STATUS: line carries a status that ends the role's work.
A file that merely exists, or says STATUS: RUNNING, is not finished.

Several --work files of one role are waited for together. Give one --brief for all of them, or one for each in the
same order. The output is then one line per file, `<work file> <text>`, in the order given.

Exit 0  finished, every file; prints the STATUS line.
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
    "health-reviewer": ("DONE", "PARTIAL"),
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
    p.add_argument("--work", required=True, action="append")
    p.add_argument("--brief", required=True, action="append")
    p.add_argument("--role", required=True)
    p.add_argument("--timeout", required=True, type=float)
    p.add_argument("--interval", type=float, default=5)
    a = p.parse_args(argv)          # argparse exits 2 on a usage error
    role = a.role.rsplit(":", 1)[-1]
    if role not in TERMINAL:
        print("unknown role %r; expected one of %s" % (a.role, ", ".join(sorted(TERMINAL))), file=sys.stderr)
        return 2
    if len(a.brief) not in (1, len(a.work)):
        print("%d --brief for %d --work; give one for all, or one for each" % (len(a.brief), len(a.work)),
              file=sys.stderr)
        return 2
    for brief in a.brief:
        if not os.path.isfile(brief):
            print("no brief file at %s; write the brief before every start" % brief, file=sys.stderr)
            return 2
    pairs = list(zip(a.work, a.brief if len(a.brief) > 1 else a.brief * len(a.work)))
    deadline = time.monotonic() + a.timeout
    while True:
        looks = []
        for work, brief in pairs:
            try:
                looks.append(look(work, brief, role))
            except OSError as e:
                looks.append((1, "cannot read: %s" % e))
        code = max(code for code, _ in looks)
        left = deadline - time.monotonic()
        if code == 0 or left <= 0:
            for work, (_, text) in zip(a.work, looks):
                print(text if len(a.work) == 1 else "%s %s" % (work, text))
            return code
        time.sleep(max(0.01, min(a.interval, left)))


if __name__ == "__main__":
    sys.exit(main())
