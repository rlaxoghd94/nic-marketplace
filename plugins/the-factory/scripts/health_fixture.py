"""Shared tools of the health check tests (test_health*.py).

    import health_fixture
    health_fixture.guard()          # first, before any engine module is imported

    class Mine(health_fixture.HealthCase):
        language = "en"             # default "ko"

        def test_something(self):
            repo = self.make_repo("alpha-svc")
            planned = self.ok(self.hk("plan", repo=repo))
            self.complete(repo)

Nothing here imports an engine module at import time, and this file imports on Python 3.8.
"""
import collections
import contextlib
import importlib
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

SCRIPTS = os.path.dirname(os.path.abspath(__file__))
LAUNCHER = os.path.join(SCRIPTS, "hk")

# The repository make_repo writes unless it is given files: three bundles (@config, lib, app), app calls lib.
FILES = {
    "pyproject.toml": '[project]\nname = "demo"\n',
    "lib/value.py": 'def read(): return "hello"\n',
    "app/entry.py": "from lib.value import read\nprint(read())\n",
}

PROFILE = """# profile

language: {language}
mode: workspace

## Repos

| repo | path | default-branch | format | lint | test | build | test-paths |
| --- | --- | --- | --- | --- | --- | --- | --- |
{rows}"""

TEXT = {
    "ko": {"overview": "요약", "reason": "확인함", "title": "결과가 버려진다", "evidence": "근거 줄",
           "impact": "호출이 실패한다", "fix": "결과를 전달한다", "test": "호출 결과를 확인한다"},
    "en": {"overview": "Overview", "reason": "Checked", "title": "The result is lost", "evidence": "The cited line",
           "impact": "The call fails", "fix": "Pass the result on", "test": "Check what the call returns"},
}

Result = collections.namedtuple("Result", "code out err")


def guard(version=None):
    """Raise unittest.SkipTest below Python 3.11. `version` defaults to sys.version_info."""
    if tuple(version or sys.version_info)[:2] < (3, 11):
        raise unittest.SkipTest("Python 3.11 or newer is required")


def parse_show(parts):
    """Read the texts that `show` printed, one per part (C4), into a dict.

    Keys: every record name (`task`, `mode`, `language`, `area`, `bundle`, `previous_summary`, `imports`,
    `prior_keys` or `candidates`) with its decoded JSON, `receipt` (str), and `source`: a list of
    {"path", "first", "last", "lines": {line number: text}}. Records cut with `>> ` are joined before decoding.
    """
    records, current_file = [], None
    for number, text in enumerate(parts, 1):
        lines = text[:-1].split("\n") if text.endswith("\n") else text.split("\n")
        header = "part %d/%d" % (number, len(parts))
        if lines[0] != header:
            raise AssertionError("expected %r, got %r" % (header, lines[0][:80]))
        body = lines[1:]
        if number > 1 and body and body[0] == current_file:  # the FILE line written again
            body = body[1:]
        for line in body:
            if line.startswith(">> "):
                records[-1] += line[3:]
                continue
            if line.startswith("FILE "):
                current_file = line
            records.append(line)
    shown = {"source": []}
    for record in records:
        name, _, rest = record.partition(" ")
        if name == "FILE":
            path, end = json.JSONDecoder().raw_decode(rest)
            first, last = (int(n) for n in rest[end:].split())
            shown["source"].append({"path": path, "first": first, "last": last, "lines": {}})
        elif name == "receipt":
            shown["receipt"] = rest
        elif name.isdigit():
            shown["source"][-1]["lines"][int(name)] = json.loads(rest)
        else:
            shown[name] = json.loads(rest)
    return shown


def tree(root):
    """Every file and folder below `root`, sorted, as paths relative to it. Folders end with "/"."""
    found = []
    for folder, dirs, files in os.walk(root):
        rel = os.path.relpath(folder, root)
        rel = "" if rel == "." else rel + "/"
        found.extend(rel + d + "/" for d in dirs)
        found.extend(rel + f for f in files)
    return sorted(found)


class HealthCase(unittest.TestCase):
    """A scratch factory home at self.home (language: cls.language) inside the scratch folder self.tmp."""

    language = "ko"

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.tmp = os.path.realpath(temp.name)
        env = mock.patch.dict(os.environ, {
            "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1",
            "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@example.com",
            "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@example.com",
        })
        env.start()
        self.addCleanup(env.stop)
        for name in ("GIT_DIR", "GIT_WORK_TREE", "GIT_COMMON_DIR", "GIT_INDEX_FILE"):
            os.environ.pop(name, None)  # put back by env.stop
        self.home = os.path.join(self.tmp, "home")
        self._rows = []
        self.write_profile()

    # -- files, repositories ------------------------------------------------------------------------------------

    def put(self, root, name, text):
        """Write `text` to `root`/`name`, making folders. Returns the path."""
        path = os.path.join(root, name)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8", newline="") as stream:
            stream.write(text)
        return path

    def read_json(self, *path):
        """The decoded JSON of the file at os.path.join(*path)."""
        with open(os.path.join(*path), encoding="utf-8") as stream:
            return json.load(stream)

    def git(self, repo, *args):
        """Run git in `repo` and return its stdout."""
        return subprocess.check_output(["git", "-C", repo, *args], text=True, stderr=subprocess.PIPE)

    def commit(self, repo, message="change"):
        """Commit everything in `repo`."""
        self.git(repo, "add", "-A")
        self.git(repo, "commit", "-q", "-m", message)

    def write_profile(self):
        """(Re)write the home's PROJECT.md from the registered repositories."""
        rows = "".join("| %s | %s | main | UNKNOWN | UNKNOWN | UNKNOWN | UNKNOWN | UNKNOWN |\n" % row
                       for row in self._rows)
        self.put(self.home, ".the-factory/PROJECT.md", PROFILE.format(language=self.language, rows=rows))

    def register(self, name, repo):
        """Add a row for `repo` to the home's Repos table."""
        self._rows.append((name, os.path.relpath(repo, self.home)))
        self.write_profile()

    def make_repo(self, name, files=None, inside=True, registered=True, marker=None):
        """A committed git repository with `files` ({path: text}, default FILES). Returns its top folder.

        inside: under the home (`<home>/<name>`), else beside it (`<tmp>/outside/<name>`).
        registered: with a row `name` in the Repos table, so its records are `health/<name>/`.
        marker: write `.git/info/the-factory-home`. Default: only outside the home, where nothing else leads to it.
        """
        repo = os.path.join(self.home, name) if inside else os.path.join(self.tmp, "outside", name)
        os.makedirs(repo)
        self.git(repo, "init", "-q", "-b", "main")
        for path, text in (FILES if files is None else files).items():
            self.put(repo, path, text)
        self.commit(repo, "init")
        if (not inside) if marker is None else marker:
            self.put(repo, ".git/info/the-factory-home", self.home + "\n")
        if registered:
            self.register(name, repo)
        return repo

    def records(self, name):
        """The records folder R of the repository `name`."""
        return os.path.join(self.home, ".the-factory", "health", name)

    def forget(self, name):
        """Delete the records of `name`, so that the next plan starts anew."""
        shutil.rmtree(self.records(name))

    # -- running HK ---------------------------------------------------------------------------------------------

    def hk(self, *args, repo=None, cwd=None, stdin=None):
        """Run `sh scripts/hk [--repo repo] args...` as a subprocess. Returns Result(code, out, err).

        cwd defaults to self.tmp, which is no repository. stdin is a str.
        """
        command = ["sh", LAUNCHER] + ([] if repo is None else ["--repo", repo]) + list(args)
        done = subprocess.run(command, cwd=cwd or self.tmp, input=stdin or "", capture_output=True, text=True,
                              encoding="utf-8", timeout=120)
        return Result(done.returncode, done.stdout, done.stderr)

    def main(self, *args, repo=None, cwd=None, stdin=None):
        """The same as hk(), but calls health.main(argv) in this process. Returns Result(code, out, err)."""
        health = importlib.import_module("health")
        argv = ([] if repo is None else ["--repo", repo]) + list(args)
        out, err = (io.TextIOWrapper(io.BytesIO(), encoding="utf-8", newline="\n") for _ in range(2))
        source = io.TextIOWrapper(io.BytesIO((stdin or "").encode("utf-8")), encoding="utf-8")
        before = os.getcwd()
        os.chdir(cwd or self.tmp)
        try:
            with mock.patch.object(sys, "stdin", source), contextlib.redirect_stdout(out), \
                    contextlib.redirect_stderr(err):
                try:
                    code = health.main(argv)
                except SystemExit as stop:
                    code = stop.code
        finally:
            os.chdir(before)
        texts = []
        for stream in (out, err):
            stream.flush()
            texts.append(stream.buffer.getvalue().decode("utf-8"))
        return Result(code, *texts)

    def ok(self, result):
        """Assert that `result` succeeded and return its stdout as JSON."""
        self.assertEqual(result.code, 0, "exit %s\nstdout: %s\nstderr: %s" % (result.code, result.out, result.err))
        return json.loads(result.out)

    # -- reviewers ----------------------------------------------------------------------------------------------

    def show(self, task, repo, run=None):
        """Read every part of `show <task>` and return parse_show() of them, plus "parts": the raw texts.

        run: self.main (default) or self.hk.
        """
        run = run or self.main
        parts, total = [], 1
        while len(parts) < total:
            extra = ["--part", str(len(parts) + 1)] if parts else []
            result = run("show", task, *extra, repo=repo)
            self.assertEqual(result.code, 0, result.err)
            parts.append(result.out)
            total = int(result.out.split("\n", 1)[0].rsplit("/", 1)[1])
        shown = parse_show(parts)
        shown["parts"] = parts
        return shown

    def issue(self, shown, **fields):
        """A valid finding on the first line shown, in the class's language. `fields` replace any of its keys."""
        source = shown["source"][0]
        text = TEXT[self.language]
        found = {"path": source["path"], "line": source["first"], "symbol": "call", "rule": "lost-result",
                 "severity": "high", "dep": None}
        found.update({k: text[k] for k in ("title", "evidence", "impact", "fix", "test")})
        found.update(fields)
        return found

    def submission(self, shown, issues=(), summary=None, decision="confirm", verdicts=None, overview=None,
                   checks=None):
        """A valid submission (C5) for what show() returned.

        issues: dicts of fields, each completed by issue() (`{}` is the default finding).
        summary: {symbol: contract}, default {"call": "same"}. A changed one makes callers be checked again.
        decision: the verdict on every candidate of a challenge; verdicts: {id: decision} for single ones.
        overview: str. checks: {import key: {"status", "reason"}} for single ones, default all "verified".
        """
        text = TEXT[self.language]
        data = {"receipt": shown["receipt"]}
        if shown["mode"] == "challenge":
            data["verdicts"] = {c["id"]: {"decision": (verdicts or {}).get(c["id"], decision),
                                          "reason": text["reason"]} for c in shown["candidates"]}
            return data
        answers = {key: {"status": "verified", "reason": text["reason"]} for key in shown["imports"]}
        answers.update(checks or {})
        data.update(overview=overview or text["overview"],
                    summary={"call": "same"} if summary is None else summary,
                    checks=answers, issues=[self.issue(shown, **fields) for fields in issues])
        return data

    def do_task(self, task, repo, agent=None, run=None, shown=None, **answer):
        """show -> submit -> bind -> accept one task handed out by `next`. Returns what `accept` printed.

        agent defaults to a name of its own per task, so a challenger is never the author.
        answer: the keyword arguments of submission().
        """
        run = run or self.main
        agent = agent or "agent-" + task
        shown = shown or self.show(task, repo, run=run)
        data = json.dumps(self.submission(shown, **answer), ensure_ascii=False)
        self.ok(run("submit", task, repo=repo, stdin=data))
        self.ok(run("bind", task, agent, repo=repo))
        return self.ok(run("accept", task, agent, repo=repo))

    def complete(self, repo, answer=None, slots=4):
        """plan, start and then next/do_task until the check is complete, in this process.

        answer: called with what show() returned, returns the keyword arguments of submission() for that task.
        `parallel.sample` is replaced by (0.2, 50). Returns the last output of `next` (or of `plan`, when there
        was nothing to do) with "done": [(area, mode), ...] added.
        """
        parallel = importlib.import_module("parallel")
        done = []
        with mock.patch.object(parallel, "sample", lambda *a, **k: (0.2, 50)):
            planned = self.ok(self.main("plan", repo=repo))
            if planned["status"] == "complete":
                return dict(planned, done=done)
            if planned["status"] == "planned":
                self.ok(self.main("start", planned["run"], repo=repo))
            for _ in range(100):
                step = self.ok(self.main("next", "--slots", str(slots), repo=repo))
                if step["status"] == "complete":
                    return dict(step, done=done)
                self.assertTrue(step["tasks"], "next handed out nothing: %r" % step)
                for job in step["tasks"]:
                    shown = self.show(job["task"], repo)
                    self.do_task(job["task"], repo, shown=shown, **(answer(shown) if answer else {}))
                    done.append((job["area"], job["mode"]))
        self.fail("the check does not converge")
