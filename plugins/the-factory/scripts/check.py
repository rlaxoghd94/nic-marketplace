#!/usr/bin/env python3
"""the-factory phase gates: is this phase finished? Decided here, not by the model that did the work.

    python3 check.py <home> <topic> verify|report [--verifier <path>]

<home> is the folder that contains .the-factory/. Reads files and `git rev-parse`; writes nothing.
Exit 0 and `ok` when the gate holds. Exit 1 with one line per problem otherwise. Exit 2 on a usage
error or a missing topic.

verify: the verifier's work file is finished, accounts for every AC of the spec exactly once with a
        valid verdict, its STATUS agrees with its rows, and its Ranges end at the tip of each repository's topic branch.
report: verify holds, and attempts/<attempt>.md carries the verifier's table unchanged and the
        current head and tree of every repository.

Tables are found by their header row and IDs by their shape, so files written from the ko
templates (translated headings) are read the same way.
"""
import glob
import os
import re
import subprocess
import sys

GATES = ("verify", "report")
VERIFIER_STATUS = ("PASS", "FAIL", "INCOMPLETE")
VERDICTS = ("PASS", "FAIL", "UNVERIFIED")
AC_ID = r"[A-Za-z][A-Za-z0-9]*-AC[0-9]+[A-Za-z]?"
AC_LINE = re.compile(r"^\s*[-*]\s+(" + AC_ID + r")\s*:")
REQUIREMENT_HEADINGS = ("requirements", "요구사항")
GIT_TIMEOUT = 10


# ---------- parsing ----------

def read(path):
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            return f.read()
    except OSError:
        return None


def strip_comments(text):
    return re.sub(r"<!--.*?-->", "", text, flags=re.S)


def squash(s):
    return " ".join((s or "").split())


def blank(v):
    """'-', '' and template placeholders '<...>' mean no value."""
    v = (v or "").strip()
    return v in ("", "-") or (v.startswith("<") and v.endswith(">"))


def kv(text, key):
    m = re.search(r"^" + re.escape(key) + r":[ \t]*(.*)$", text, flags=re.M)
    return m.group(1).strip() if m else None


def cells(line, limit=0):
    """Cells of a pipe-table row. With `limit`, the last cell keeps any further pipes (commands in evidence)."""
    s = line.strip()
    if s.startswith("|"):
        s = s[1:]
    if s.endswith("|") and not s.endswith("\\|"):
        s = s[:-1]
    parts = s.split("|", limit - 1) if limit else s.split("|")
    return [p.strip() for p in parts]


def is_rule(row):
    return all(re.fullmatch(r":?-{3,}:?", c) for c in row if c) and any(row)


def table(text, first, limit=0):
    """Rows (lists of cells) of the first pipe table whose header starts with the cells in `first`. None if absent."""
    rows = None
    for line in text.splitlines():
        if not line.strip().startswith("|"):
            if rows is not None:
                break
            continue
        row = cells(line, limit)
        if rows is None:
            if [c.lower() for c in row[:len(first)]] == list(first):
                rows = []
        elif not is_rule(row):
            rows.append(row + [""] * (max(limit, len(first)) - len(row)))
    return rows


def spec_acs(text):
    """AC IDs of the spec's Requirements section, in order. The whole file when the heading is not found."""
    lines = strip_comments(text).splitlines()
    start = end = None
    for i, line in enumerate(lines):
        m = re.match(r"^##\s+(.*?)\s*$", line)
        if not m:
            continue
        if start is None and m.group(1).lower() in REQUIREMENT_HEADINGS:
            start = i + 1
        elif start is not None:
            end = i
            break
    body = lines[start:end] if start is not None else lines
    return [m.group(1) for m in (AC_LINE.match(l) for l in body) if m]


def status_of(text):
    """Value of the first STATUS: line, or None. A value that is not a single word is returned whole."""
    m = re.search(r"^STATUS:[ \t]*(.*)$", text, flags=re.M)
    return squash(m.group(1)) if m else None


def verdict_of(cell):
    m = re.match(r"(PASS|FAIL|UNVERIFIED)\b", cell.strip().strip("*`"))
    return m.group(1) if m else None


def ac_rows(text):
    """The `| AC | repo | verdict | evidence |` table as [(ac, repo, verdict cell, evidence)], or None."""
    rows = table(text, ("ac", "repo"), limit=4)
    if rows is None:
        return None
    return [tuple(squash(c) for c in r[:4]) for r in rows if not blank(r[0])]


def ranges_of(text):
    """`Ranges: api a..b, web c..d` -> {repo: head}. None when there is no Ranges line."""
    line = kv(text, "Ranges")
    if line is None:
        return None
    out = {}
    for m in re.finditer(r"([^\s,]+)\s+[^\s,]+?\.{2,3}([^\s,]+)", line):
        out[m.group(1)] = m.group(2).strip("`")
    return out


def sha_matches(short, full):
    short = (short or "").strip("`").lower()
    return bool(full) and len(short) >= 7 and re.fullmatch(r"[0-9a-f]+", short) is not None and full.startswith(short)


# ---------- the topic on disk ----------

def git_ids(path, ref="HEAD"):
    """(commit, tree) of `ref` in the repository at `path`, or (None, reason). `ref` is HEAD or refs/heads/<branch>."""
    try:
        out = subprocess.run(["git", "-C", path, "rev-parse", "--verify", "--quiet", ref + "^{commit}"],
                             capture_output=True, text=True, timeout=GIT_TIMEOUT)
        if out.returncode == 0:
            commit = out.stdout.strip()
            out = subprocess.run(["git", "-C", path, "rev-parse", "--verify", "--quiet", ref + "^{tree}"],
                                 capture_output=True, text=True, timeout=GIT_TIMEOUT)
            if out.returncode == 0:
                return commit, out.stdout.strip()
        elif ref != "HEAD" and subprocess.run(["git", "-C", path, "rev-parse", "--git-dir"], capture_output=True,
                                              text=True, timeout=GIT_TIMEOUT).returncode == 0:
            return None, "has no branch %s" % ref[len("refs/heads/"):]
    except (OSError, subprocess.SubprocessError) as e:
        return None, "git did not answer (%s)" % type(e).__name__
    return None, "not a git repository with a commit"


class Topic:
    def __init__(self, home, topic, verifier_path=None):
        self.home = os.path.abspath(home)
        self.factory = os.path.join(self.home, ".the-factory")
        self.dir = os.path.join(self.factory, topic)
        self.problems = []
        self.verifier_path = verifier_path or self.latest_verifier()
        self.repos = self.state_repos()      # [(name, head, tree)] for every row of STATE.md's Repos table
        self.verifier_rows = None

    def name(self, path):
        rel = os.path.relpath(path, self.dir)
        return path if rel.startswith("..") else rel

    def add(self, where, what):
        self.problems.append("%s: %s" % (where, what))

    def latest_verifier(self):
        found = glob.glob(os.path.join(glob.escape(self.dir), "work", "*-verifier.md"))
        return max(found, key=os.path.getmtime) if found else None

    def state_repos(self):
        state = read(os.path.join(self.dir, "STATE.md"))
        if state is None:
            self.add("STATE.md", "file is missing")
            return []
        self.attempt = kv(strip_comments(state), "attempt")
        rows = table(strip_comments(state), ("repo", "branch"))
        names = [r[0] for r in rows or [] if not blank(r[0])]
        # The topic's code is its branch, wherever that branch is checked out: the registered path may hold
        # another branch while the topic lives in a worktree. gate.py reads the approved tree the same way.
        branches = {r[0]: r[1].strip("`") for r in rows or [] if len(r) > 1 and not blank(r[1])}
        self.refs = {}
        if not names:
            self.add("STATE.md", "the Repos table has no repository; there is nothing to check a verdict against")
            return []
        project = read(os.path.join(self.factory, "PROJECT.md"))
        if project is None:
            self.add("PROJECT.md", "file is missing")
            return []
        paths = {r[0]: r[1] for r in table(strip_comments(project), ("repo", "path")) or []}
        out = []
        for name in names:
            if blank(paths.get(name)):
                self.add("PROJECT.md", "repository %s of STATE.md has no path in the Repos table" % name)
                continue
            path = os.path.join(self.home, paths[name])
            ref = "refs/heads/" + branches[name] if name in branches else "HEAD"
            self.refs[name] = branches.get(name, "HEAD")
            head, tree = git_ids(path, ref)
            if head is None:
                self.add("repository %s" % name, "%s at %s" % (tree, path))
                continue
            out.append((name, head, tree))
        return out

    # ---- gate: verify ----

    def verify(self):
        spec = read(os.path.join(self.dir, "spec.md"))
        wanted = spec_acs(spec) if spec is not None else []
        if spec is None:
            self.add("spec.md", "file is missing")
        elif not wanted:
            self.add("spec.md", "no acceptance criterion (`- R1-AC1: ...`) found")

        if self.verifier_path is None:
            self.add("work/", "no verifier work file (*-verifier.md); the verifier has not written one")
            return
        text = read(self.verifier_path)
        vf = self.name(self.verifier_path)
        if text is None:
            self.add(vf, "verifier work file cannot be read")
            return

        status = status_of(text)
        if status is None:
            self.add(vf, "no STATUS: line")
        elif status == "RUNNING":
            self.add(vf, "STATUS is RUNNING; the verifier did not finish")
        elif status not in VERIFIER_STATUS:
            self.add(vf, "STATUS is %r; expected one of %s" % (status, " | ".join(VERIFIER_STATUS)))

        rows = ac_rows(text)
        if rows is None:
            self.add(vf, "no `| AC | repo | verdict | evidence |` table")
        else:
            self.verifier_rows = rows
            self.check_rows(vf, rows, wanted, status)
        self.check_ranges(vf, text)

    def check_rows(self, vf, rows, wanted, status):
        seen = [r[0] for r in rows]
        if wanted:
            for ac in wanted:
                if seen.count(ac) == 0:
                    self.add(vf, "%s is in spec.md but has no row in the Acceptance criteria table" % ac)
            for ac in dict.fromkeys(seen):
                if ac not in wanted:
                    self.add(vf, "%s has a row but is not an AC of spec.md" % ac)
        for ac in dict.fromkeys(seen):
            if seen.count(ac) > 1:
                self.add(vf, "%s has %d rows; each AC gets exactly one" % (ac, seen.count(ac)))
        verdicts = []
        for ac, _repo, cell, _ev in rows:
            v = verdict_of(cell)
            verdicts.append(v)
            if v is None:
                self.add(vf, "%s verdict is %r; it must start with one of %s" % (ac, cell, " | ".join(VERDICTS)))
        if status == "PASS":
            for (ac, _r, _c, _e), v in zip(rows, verdicts):
                if v is not None and v != "PASS":
                    self.add(vf, "STATUS is PASS but %s is %s" % (ac, v))
        elif status in ("INCOMPLETE",):
            for (ac, _r, _c, _e), v in zip(rows, verdicts):
                if v == "FAIL":
                    self.add(vf, "STATUS is %s but %s is FAIL; a FAIL row requires STATUS: FAIL" % (status, ac))

    def check_ranges(self, vf, text):
        ranges = ranges_of(text)
        if ranges is None:
            self.add(vf, "no Ranges: line")
            return
        for name, head, _tree in self.repos:
            if name not in ranges:
                self.add(vf, "Ranges does not name repository %s" % name)
            elif not sha_matches(ranges[name], head):
                self.add(vf, "Ranges head for %s is %s but %s is at %s; the verdict is for another commit"
                         % (name, ranges[name], self.refs[name], head[:12]))

    # ---- gate: report ----

    def report(self):
        attempt = getattr(self, "attempt", None)
        if blank(attempt):
            self.add("STATE.md", "no attempt: value")
            return
        rel = "attempts/%s.md" % attempt
        text = read(os.path.join(self.dir, "attempts", "%s.md" % attempt))
        if text is None:
            self.add(rel, "the report is missing")
            return
        text = strip_comments(text)

        rows = ac_rows(text)
        if rows is None:
            self.add(rel, "no `| AC | repo | verdict | evidence |` table")
        elif self.verifier_rows is not None:
            self.compare_rows(rel, rows)

        header = table(text, ("repo", "branch", "base", "head", "tree"))
        if header is None:
            self.add(rel, "no `| repo | branch | base | head | tree |` table")
            return
        by_repo = {r[0]: r for r in header}
        for name, head, tree in self.repos:
            row = by_repo.get(name)
            if row is None:
                self.add(rel, "the header table has no row for repository %s" % name)
                continue
            if not sha_matches(row[3], head):
                self.add(rel, "head of %s is %s but %s is at %s"
                         % (name, row[3] or "empty", self.refs[name], head[:12]))
            if not sha_matches(row[4], tree):
                self.add(rel, "tree of %s is %s but the tree of %s is %s; the code changed after the report"
                         % (name, row[4] or "empty", self.refs[name], tree[:12]))

    def compare_rows(self, rel, rows):
        theirs, mine = {}, {}
        for r in self.verifier_rows:
            theirs.setdefault(r[0], r)
        for r in rows:
            mine.setdefault(r[0], r)
        vf = self.name(self.verifier_path)
        for ac, want in theirs.items():
            got = mine.get(ac)
            if got is None:
                self.add(rel, "%s is in %s but has no row in the report" % (ac, vf))
                continue
            for i, column in ((1, "repo"), (2, "verdict"), (3, "evidence")):
                if got[i] != want[i]:
                    self.add(rel, "%s %s differs from %s: report has %r, verifier has %r"
                             % (ac, column, vf, got[i], want[i]))
        for ac in mine:
            if ac not in theirs:
                self.add(rel, "%s has a row in the report but none in %s" % (ac, vf))
        if len(rows) != len(mine):
            self.add(rel, "an AC has more than one row in the report")


def problems(home, topic, gate, verifier_path=None):
    """Why `gate` does not hold for the topic, one string per problem. Empty when it holds."""
    if gate not in GATES:
        raise ValueError("unknown gate: %r" % (gate,))
    t = Topic(home, topic, verifier_path)
    t.verify()
    if gate == "report":
        t.report()
    return t.problems


def main(argv):
    args = list(argv)
    verifier = None
    if "--verifier" in args:
        i = args.index("--verifier")
        if i + 1 >= len(args):
            print("usage: check.py <home> <topic> verify|report [--verifier <path>]", file=sys.stderr)
            return 2
        verifier = args[i + 1]
        del args[i:i + 2]
    if len(args) != 3 or args[2] not in GATES:
        print("usage: check.py <home> <topic> verify|report [--verifier <path>]", file=sys.stderr)
        return 2
    home, topic, gate = args
    if not os.path.isdir(os.path.join(home, ".the-factory", topic)):
        print("no topic %r under %s" % (topic, os.path.join(home, ".the-factory")), file=sys.stderr)
        return 2
    try:
        found = problems(home, topic, gate, verifier)
    except Exception as e:  # a gate that crashes must not read as a gate that holds
        found = ["check.py: %s: %s" % (type(e).__name__, e)]
    if found:
        print("\n".join(found))
        return 1
    print("ok")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
