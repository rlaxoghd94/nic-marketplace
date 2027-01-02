#!/usr/bin/env python3
"""the-factory phase gates: is this phase finished? Decided here, not by the model that did the work.

    python3 check.py <home> <topic> plan
    python3 check.py <home> <topic> task <id> --since <commit> [--fix]
    python3 check.py <home> <topic> verify|report [--verifier <path>]
    python3 check.py <home> <topic> ui

<home> is the folder that contains .the-factory/. Reads files and `git rev-parse`; writes nothing.
Exit 0 and `ok` when the gate holds. Exit 1 with one line per problem otherwise. Exit 2 on a usage
error or a missing topic.

STATE.md's `format:` line says how the topic is written: 2 is the current format, no line is the old
one. The command line refuses an old topic and names `ledger.py migrate`; `problems`, which the
dashboard calls, still reads it. Any other value is refused by both. events.jsonl is read by no gate.

plan:   every AC of the spec is covered by a task that is not retired, every task names a registered
        repository and files it owns, `after` points at tasks that exist, no two parallel tasks
        of one repository own the same ground, and an implementer that shares an AC with a
        test-writer of its repository comes after it and owns none of its test paths.
task:   the task's work file says DONE (with a root cause when --fix), it committed something since
        <commit>, left nothing it owns uncommitted, and every file it changed is one it owns.
verify: the verifier's work file is finished, accounts for every AC of the spec exactly once with a
        valid verdict and evidence behind every PASS and FAIL, its STATUS agrees with its rows, and its Ranges end at the tip of each repository's topic branch.
report: verify holds, and attempts/<attempt>.md carries the verifier's table unchanged and the
        current head and tree of every repository. When a ui-reviewer wrote a work file, the report
        carries its Checks table unchanged too.
ui:     the ui-reviewer's work file is finished, gives each of U1..U10 exactly one verdict with
        evidence behind every PASS and FAIL and a finding behind every FAIL, its STATUS agrees with
        its rows, and the Ranges it names end at the tip of those repositories' topic branches.
        When the spec names an approved mock, U10 is not N/A.

Tables are found by their header row and IDs by their shape, so files written from the ko
templates (translated headings) are read the same way.
"""
import glob
import os
import re
import shlex
import subprocess
import sys

GATES = ("plan", "task", "verify", "report", "ui")
UI_CHECKS = tuple("U%d" % i for i in range(1, 11))
UI_VERDICTS = ("PASS", "FAIL", "UNVERIFIED", "N/A")
TASK_COLUMNS = ("id", "repo", "reqs", "agent", "model/effort", "owns", "after", "parallel", "status", "merged", "work")
TASK_ID = re.compile(r"[A-Za-z]+[0-9]+[A-Za-z]?")
VERIFIER_STATUS = ("PASS", "FAIL", "INCOMPLETE")
VERDICTS = ("PASS", "FAIL", "UNVERIFIED")
AC_ID = r"[A-Za-z][A-Za-z0-9]*-AC[0-9]+[A-Za-z]?"
AC_LINE = re.compile(r"^\s*[-*]\s+(" + AC_ID + r")\s*:")
REQUIREMENT_HEADINGS = ("requirements", "요구사항")
GIT_TIMEOUT = 10
FORMAT = "2"          # STATE.md's `format:` line; a topic without one is the old format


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


def format_of(home, topic):
    """STATE.md's `format:` value, or None: an old-format topic, or no STATE.md (the gates report that)."""
    return kv(strip_comments(read(os.path.join(home, ".the-factory", topic, "STATE.md")) or ""), "format")


def unknown_format(value):
    return "STATE.md: 이 플러그인 버전이 모르는 형식입니다 (format: %s)" % value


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


def spec_mock(text):
    """The path the spec's `Mock:` line names, relative to the topic folder, or None for `none`, a placeholder or no line."""
    value = kv(strip_comments(text or ""), "Mock")
    if blank(value):
        return None
    first = value.split()[0].strip("`")
    return None if first.lower().rstrip(".,;:") == "none" else first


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


def ui_rows(text):
    """The `| check | verdict | evidence |` table as [(check id, verdict cell, evidence)], or None."""
    rows = table(text, ("check", "verdict"), limit=3)
    if rows is None:
        return None
    out = []
    for r in rows:
        m = re.match(r"[`*]*(U\d+)\b", r[0].strip())
        if m:
            out.append((m.group(1), squash(r[1]), squash(r[2])))
    return out


def ui_verdict_of(cell):
    m = re.match(r"(PASS|FAIL|UNVERIFIED|N/A)(?![\w/])", cell.strip().strip("*`"))
    return m.group(1) if m else None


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


def items(cell):
    """Comma-separated values of a table cell, without backticks; '-' and '' give none."""
    return [] if blank(cell) else [v for v in (x.strip().strip("`").strip() for x in cell.split(",")) if v]


# ---------- owned paths ----------

WILD = re.compile(r"[*?\[]")


def norm(pattern):
    p = pattern.strip()
    while p.startswith("./"):
        p = p[2:]
    return p + "**" if p.endswith("/") else p


def glob_regex(pattern):
    out, i, p = [], 0, norm(pattern)
    while i < len(p):
        if p.startswith("**/", i):
            out.append("(?:.*/)?")
            i += 3
        elif p.startswith("**", i):
            out.append(".*")
            i += 2
        elif p[i] == "*":
            out.append("[^/]*")
            i += 1
        elif p[i] == "?":
            out.append("[^/]")
            i += 1
        else:
            out.append(re.escape(p[i]))
            i += 1
    return re.compile("".join(out))


def owned(path, patterns):
    """Is `path` (relative to the repository) matched by one of the `owns` patterns? A plain path also owns what is under it."""
    for raw in patterns:
        p = norm(raw)
        if not WILD.search(p):
            if path == p or path.startswith(p.rstrip("/") + "/"):
                return True
        elif glob_regex(p).fullmatch(path):
            return True
    return False


def may_overlap(a, b):
    """Could two `owns` patterns match the same file? Decided from the text alone; when unsure, yes."""
    a, b = norm(a), norm(b)
    wa, wb = WILD.search(a), WILD.search(b)
    if not wa and not wb:
        return a == b or a.startswith(b.rstrip("/") + "/") or b.startswith(a.rstrip("/") + "/")
    if not wa or not wb:
        plain, pattern, w = (a, b, wb) if not wa else (b, a, wa)
        return owned(plain, [pattern]) or pattern[:w.start()].startswith(plain.rstrip("/") + "/")
    pa, pb = a[:wa.start()], b[:wb.start()]
    if not (pa.startswith(pb) or pb.startswith(pa)):
        return False
    sa, sb = re.split(r"[*?\]]", a)[-1], re.split(r"[*?\]]", b)[-1]
    return not (sa and sb and not (sa.endswith(sb) or sb.endswith(sa)))


# ---------- the topic on disk ----------

def git_out(path, *args):
    """stdout of a git command in `path`, or None when it fails."""
    try:
        out = subprocess.run(["git", "-C", path] + list(args), capture_output=True, text=True, timeout=GIT_TIMEOUT)
    except (OSError, subprocess.SubprocessError):
        return None
    return out.stdout if out.returncode == 0 else None


def checkout_of(path, branch):
    """The working tree that has `branch` checked out, among the worktrees of the repository at `path`, or None."""
    listing = git_out(path, "worktree", "list", "--porcelain") or ""
    here = None
    for line in listing.splitlines():
        if line.startswith("worktree "):
            here = line[len("worktree "):]
        elif line == "branch refs/heads/" + branch:
            return here
    return None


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
        self.repos = []                      # [(name, head, tree)] for every row of STATE.md's Repos table
        self.verifier_rows = None
        self.ui_path = self.latest("ui-reviewer")

    def name(self, path):
        rel = os.path.relpath(path, self.dir)
        return path if rel.startswith("..") else rel

    def add(self, where, what):
        self.problems.append("%s: %s" % (where, what))

    def latest(self, role):
        found = glob.glob(os.path.join(glob.escape(self.dir), "work", "*-%s.md" % role))
        return max(found, key=os.path.getmtime) if found else None

    def latest_verifier(self):
        return self.latest("verifier")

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

    # ---- the plan ----

    def tasks(self, with_log=False):
        """Rows of STATE.md's Tasks table as dicts. With `with_log`, also the rows that were moved to LOG.md."""
        state = read(os.path.join(self.dir, "STATE.md"))
        if state is None:
            self.add("STATE.md", "file is missing")
            return None
        rows = table(strip_comments(state), ("id", "repo", "reqs"))
        if rows is None:
            self.add("STATE.md", "no `| id | repo | reqs | ... |` Tasks table")
            return None
        if with_log:
            for line in (read(os.path.join(self.dir, "LOG.md")) or "").splitlines():
                row = cells(line) if line.strip().startswith("|") else []
                if len(row) >= 9 and TASK_ID.fullmatch(row[0]) and row[0] not in [r[0] for r in rows]:
                    rows.append(row)
        return [dict(zip(TASK_COLUMNS, r + [""] * len(TASK_COLUMNS))) for r in rows if not blank(r[0])]

    def paths(self):
        project = read(os.path.join(self.factory, "PROJECT.md"))
        if project is None:
            self.add("PROJECT.md", "file is missing")
            return {}
        return {r[0]: r[1] for r in table(strip_comments(project), ("repo", "path")) or [] if not blank(r[1])}

    # ---- gate: plan ----

    def plan(self):
        spec = read(os.path.join(self.dir, "spec.md"))
        wanted = spec_acs(spec) if spec is not None else []
        if spec is None:
            self.add("spec.md", "file is missing")
        elif not wanted:
            self.add("spec.md", "no acceptance criterion (`- R1-AC1: ...`) found")
        self.mock_exists(spec)
        # The old format moved finished rows to LOG.md; a new-format Tasks table keeps every task.
        tasks = self.tasks(with_log=format_of(self.home, os.path.basename(self.dir)) is None)
        if tasks is None:
            return
        live = [t for t in tasks if t["status"].lower() != "retired"]
        if not live:
            self.add("STATE.md", "the Tasks table has no task")
            return
        paths = self.paths()
        ids = [t["id"] for t in tasks]
        requirements = {ac.split("-AC")[0] for ac in wanted}
        covered = set()
        for t in live:
            where = "task %s" % t["id"]
            if ids.count(t["id"]) > 1:
                self.add(where, "the id is used by %d rows" % ids.count(t["id"]))
            if blank(t["repo"]) or "," in t["repo"]:
                self.add(where, "repo is %r; a task works in exactly one repository" % t["repo"])
            elif paths and t["repo"] not in paths:
                self.add(where, "repository %s is not in PROJECT.md's Repos table" % t["repo"])
            if not items(t["owns"]):
                self.add(where, "owns no files")
            if not items(t["reqs"]):
                self.add(where, "covers no requirement")
            for req in items(t["reqs"]):
                if req in wanted:
                    covered.add(req)
                elif req in requirements:
                    covered.update(ac for ac in wanted if ac.split("-AC")[0] == req)
                elif wanted:
                    self.add(where, "reqs names %s, which is not a requirement or AC of spec.md" % req)
            for dep in items(t["after"]):
                if dep not in ids:
                    self.add(where, "comes after %s, which is not a task" % dep)
                elif dep == t["id"]:
                    self.add(where, "comes after itself")
        for ac in wanted:
            if ac not in covered:
                self.add("STATE.md", "%s is in spec.md but no task covers it" % ac)
        side = [t for t in live if t["parallel"].lower() == "yes"]
        for i, a in enumerate(side):
            for b in side[i + 1:]:
                if a["repo"] != b["repo"]:
                    continue
                hit = next(((x, y) for x in items(a["owns"]) for y in items(b["owns"]) if may_overlap(x, y)), None)
                if hit:
                    self.add("tasks %s and %s" % (a["id"], b["id"]),
                             "both parallel in %s and both may own the same file (%s and %s); order them with `after` or merge them"
                             % (a["repo"], hit[0], hit[1]))
        self.tests_first(tasks, live, wanted)

    def mock_dir(self, spec):
        """The approved mock's folder when the spec names one, else None. A path that leaves the topic folder is no mock."""
        rel = spec_mock(spec)
        if rel is None:
            return None
        path = os.path.normpath(os.path.join(self.dir, rel))
        return path if (path + os.sep).startswith(self.dir + os.sep) else ""

    def mock_exists(self, spec):
        path = self.mock_dir(spec)
        if path is None:
            return
        found = glob.glob(os.path.join(glob.escape(path), "*.html")) if path else []
        if not found:
            self.add("spec.md", "Mock: names %s but the topic folder has no HTML file there; the approved mock was not saved"
                     % spec_mock(spec))

    def tests_first(self, tasks, live, wanted):
        """The acceptance tests come first: an implementer that is not done yet and shares an AC with a
        test-writer of its repository must come after it, directly or not, and own none of its files."""
        def acs(t):
            reqs = items(t["reqs"])
            return {ac for ac in wanted if ac in reqs or ac.split("-AC")[0] in reqs}

        by_id = {t["id"]: t for t in tasks}

        def before(t):
            seen, todo = set(), items(t["after"])
            while todo:
                dep = todo.pop()
                if dep not in seen and dep in by_id:
                    seen.add(dep)
                    todo.extend(items(by_id[dep]["after"]))
            return seen

        writers = [t for t in live if t["agent"].strip().lower() == "test-writer"]
        for imp in live:
            if imp["agent"].strip().lower() != "implementer" or imp["status"].lower() == "done":
                continue
            for tw in writers:
                shared = sorted(acs(imp) & acs(tw))
                if tw["repo"] != imp["repo"] or not shared:
                    continue
                where = "tasks %s and %s" % (tw["id"], imp["id"])
                if tw["id"] not in before(imp):
                    self.add(where, "test-writer %s writes the acceptance tests for %s, so implementer %s must come after it (`after`)"
                             % (tw["id"], ", ".join(shared), imp["id"]))
                hit = next(((x, y) for x in items(tw["owns"]) for y in items(imp["owns"]) if may_overlap(x, y)), None)
                if hit:
                    self.add(where, "implementer %s may own test-writer %s's tests (%s and %s); give the implementer its own test paths"
                             % (imp["id"], tw["id"], hit[0], hit[1]))

    # ---- gate: task ----

    def task(self, task_id, since, fix=False):
        tasks = self.tasks()
        if tasks is None:
            return
        row = next((t for t in tasks if t["id"] == task_id), None)
        where = "task %s" % task_id
        if row is None:
            self.add(where, "has no row in STATE.md's Tasks table")
            return
        work = row["work"].strip("`") if not blank(row["work"]) else "work/%s-%s.md" % (task_id, row["agent"])
        text = read(os.path.join(self.dir, work))
        if text is None:
            self.add(work, "the work file is missing")
        else:
            status = status_of(text)
            if status != "DONE":
                self.add(work, "STATUS is %s; the task is finished only on DONE" % (status or "missing"))
            if fix:
                m = re.search(r"^##\s+Root cause\s*\n(.*?)(?=^##\s|\Z)", text, flags=re.M | re.S)
                cause = squash(m.group(1)) if m else kv(text, "Root cause")
                if blank(cause):
                    self.add(work, "a fix task with no root cause; it names the cause (path:line) before it changes code")

        path = self.paths().get(row["repo"])
        if path is None:
            self.add(where, "repository %s has no path in PROJECT.md's Repos table" % row["repo"])
            return
        path = os.path.join(self.home, path)
        state = strip_comments(read(os.path.join(self.dir, "STATE.md")) or "")
        topic_branch = next((r[1].strip("`") for r in table(state, ("repo", "branch")) or []
                             if r[0] == row["repo"] and not blank(r[1])), None)
        if topic_branch is None:
            self.add("STATE.md", "the Repos table has no branch for repository %s" % row["repo"])
            return
        own = topic_branch + "--" + task_id   # a task that ran in a worktree has its own branch until it is merged
        branch = own if git_out(path, "rev-parse", "--verify", "--quiet", "refs/heads/" + own) else topic_branch
        ref = "refs/heads/" + branch
        if git_out(path, "rev-parse", "--verify", "--quiet", ref + "^{commit}") is None:
            self.add(where, "repository %s has no branch %s at %s" % (row["repo"], branch, path))
            return
        if not re.fullmatch(r"[0-9a-fA-F]{7,40}", since or "") or \
                git_out(path, "merge-base", "--is-ancestor", since, ref) is None:
            self.add(where, "--since %s is not a commit that %s contains" % (since, branch))
            return
        if not (git_out(path, "rev-list", since + ".." + ref) or "").strip():
            self.add(where, "no commit on %s since %s" % (branch, since[:12]))
        patterns = items(row["owns"])
        changed = (git_out(path, "diff", "--name-only", since, ref) or "").splitlines()
        for f in changed:
            if not owned(f, patterns):
                self.add(where, "changed %s, which it does not own (owns: %s)" % (f, ", ".join(patterns) or "nothing"))
        tree = checkout_of(path, branch)
        for line in (git_out(tree, "status", "--porcelain", "--untracked-files=all") or "").splitlines() if tree else []:
            f = line[3:].split(" -> ")[-1].strip('"')
            if owned(f, patterns):
                self.add(where, "left %s uncommitted" % f)

    # ---- gate: verify ----

    def verify(self):
        self.repos = self.state_repos()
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
            elif v in ("PASS", "FAIL") and blank(_ev):
                self.add(vf, "%s is %s with no evidence; a verdict needs the command and what it showed" % (ac, v))
        if status == "PASS":
            for (ac, _r, _c, _e), v in zip(rows, verdicts):
                if v is not None and v != "PASS":
                    self.add(vf, "STATUS is PASS but %s is %s" % (ac, v))
        elif status in ("INCOMPLETE",):
            for (ac, _r, _c, _e), v in zip(rows, verdicts):
                if v == "FAIL":
                    self.add(vf, "STATUS is %s but %s is FAIL; a FAIL row requires STATUS: FAIL" % (status, ac))

    def check_ranges(self, vf, text, every=True):
        ranges = ranges_of(text)
        if not ranges:
            self.add(vf, "no Ranges: line")
            return
        for name, head, _tree in self.repos:
            if name not in ranges:
                if every:
                    self.add(vf, "Ranges does not name repository %s" % name)
            elif not sha_matches(ranges[name], head):
                self.add(vf, "Ranges head for %s is %s but %s is at %s; the verdict is for another commit"
                         % (name, ranges[name], self.refs[name], head[:12]))

    # ---- gate: ui ----

    def ui(self):
        self.repos = self.state_repos()
        if self.ui_path is None:
            self.add("work/", "no ui-reviewer work file (*-ui-reviewer.md); the ui-reviewer has not written one")
            return
        text = read(self.ui_path)
        uf = self.name(self.ui_path)
        if text is None:
            self.add(uf, "ui-reviewer work file cannot be read")
            return
        status = status_of(text)
        if status is None:
            self.add(uf, "no STATUS: line")
        elif status == "RUNNING":
            self.add(uf, "STATUS is RUNNING; the ui-reviewer did not finish")
        elif status not in VERIFIER_STATUS:
            self.add(uf, "STATUS is %r; expected one of %s" % (status, " | ".join(VERIFIER_STATUS)))
        rows = ui_rows(text)
        if rows is None:
            self.add(uf, "no `| check | verdict | evidence |` table")
        else:
            seen = [r[0] for r in rows]
            for check in UI_CHECKS:
                if seen.count(check) != 1:
                    self.add(uf, "%s has %d rows; each check gets exactly one" % (check, seen.count(check)))
            verdicts = {}
            for check, cell, evidence in rows:
                v = ui_verdict_of(cell)
                verdicts.setdefault(check, v)
                if check not in UI_CHECKS:
                    self.add(uf, "%s is not one of %s..%s" % (check, UI_CHECKS[0], UI_CHECKS[-1]))
                elif v is None:
                    self.add(uf, "%s verdict is %r; it must start with one of %s" % (check, cell, " | ".join(UI_VERDICTS)))
                elif v in ("PASS", "FAIL") and blank(evidence):
                    self.add(uf, "%s is %s with no evidence" % (check, v))
                if v == "FAIL" and not re.search(r"^###\s+F\d+\s+%s\b" % check, text, flags=re.M):
                    self.add(uf, "%s is FAIL but no `### F<n> %s ...` finding says what was seen" % (check, check))
            failed = [c for c, v in verdicts.items() if v == "FAIL"]
            open_ = [c for c, v in verdicts.items() if v == "UNVERIFIED"]
            if status == "FAIL" and not failed:
                self.add(uf, "STATUS is FAIL but no check is FAIL")
            elif status in ("PASS", "INCOMPLETE") and failed:
                self.add(uf, "STATUS is %s but %s is FAIL; a FAIL row requires STATUS: FAIL" % (status, failed[0]))
            elif status == "PASS" and open_:
                self.add(uf, "STATUS is PASS but %s is UNVERIFIED" % open_[0])
            elif status == "INCOMPLETE" and not open_:
                self.add(uf, "STATUS is INCOMPLETE but no check is UNVERIFIED")
            if verdicts.get("U10") == "N/A" and self.mock_dir(read(os.path.join(self.dir, "spec.md"))) is not None:
                self.add(uf, "U10 is N/A but spec.md names an approved mock; the screens were not compared with it")
        self.check_ranges(uf, text, every=False)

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

        if self.ui_path is not None:
            self.compare_ui(rel, text)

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


    def compare_ui(self, rel, text):
        theirs = ui_rows(read(self.ui_path) or "")
        uf = self.name(self.ui_path)
        mine = ui_rows(text)
        if theirs is None:
            return
        if mine is None:
            self.add(rel, "%s exists but the report has no `| check | verdict | evidence |` table" % uf)
            return
        got = {r[0]: r for r in mine}
        for want in theirs:
            row = got.get(want[0])
            if row is None:
                self.add(rel, "%s is in %s but has no row in the report" % (want[0], uf))
            elif row[1:] != want[1:]:
                self.add(rel, "%s differs from %s: report has %r, ui-reviewer has %r"
                         % (want[0], uf, " | ".join(row[1:]), " | ".join(want[1:])))


def problems(home, topic, gate, verifier_path=None, task=None, since=None, fix=False):
    """Why `gate` does not hold for the topic, one string per problem. Empty when it holds."""
    if gate not in GATES:
        raise ValueError("unknown gate: %r" % (gate,))
    fmt = format_of(home, topic)
    if fmt not in (None, FORMAT):
        return [unknown_format(fmt)]
    t = Topic(home, topic, verifier_path)
    if gate == "plan":
        t.plan()
    elif gate == "task":
        if not task or not since:
            raise ValueError("the task gate needs a task id and --since <commit>")
        t.task(task, since, fix)
    elif gate == "ui":
        t.ui()
    else:
        t.verify()
        if gate == "report":
            t.report()
    return t.problems


USAGE = ("usage: check.py <home> <topic> plan | task <id> --since <commit> [--fix] | "
         "verify|report [--verifier <path>] | ui")


def main(argv):
    args = list(argv)
    opts = {}
    for flag in ("--verifier", "--since"):
        if flag in args:
            i = args.index(flag)
            if i + 1 >= len(args):
                print(USAGE, file=sys.stderr)
                return 2
            opts[flag] = args[i + 1]
            del args[i:i + 2]
    fix = "--fix" in args
    if fix:
        args.remove("--fix")
    task = None
    if len(args) == 4 and args[2] == "task":
        task = args.pop()
    is_task = len(args) == 3 and args[2] == "task"
    if len(args) != 3 or args[2] not in GATES or is_task != bool(task and "--since" in opts) \
            or (not is_task and (fix or "--since" in opts)):
        print(USAGE, file=sys.stderr)
        return 2
    home, topic, gate = args
    if not os.path.isdir(os.path.join(home, ".the-factory", topic)):
        print("no topic %r under %s" % (topic, os.path.join(home, ".the-factory")), file=sys.stderr)
        return 2
    if format_of(home, topic) is None and os.path.isfile(os.path.join(home, ".the-factory", topic, "STATE.md")):
        ledger = os.path.join(os.path.dirname(os.path.abspath(__file__)), "ledger.py")
        print("STATE.md: old-format topic; convert it first: python3 %s migrate %s %s"
              % (shlex.quote(ledger), shlex.quote(home), shlex.quote(topic)))
        return 1
    try:
        found = problems(home, topic, gate, opts.get("--verifier"), task, opts.get("--since"), fix)
    except Exception as e:  # a gate that crashes must not read as a gate that holds
        found = ["check.py: %s: %s" % (type(e).__name__, e)]
    if found:
        print("\n".join(found))
        return 1
    print("ok")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
