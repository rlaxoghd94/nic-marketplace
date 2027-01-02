"""Tests for gate.py. Each test pipes one PreToolUse payload to the hook, as Claude Code does.

Run: python3 -m unittest discover -s hooks -p 'test_*.py'
"""
import json
import os
import subprocess
import sys
import tempfile
import unittest

GATE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "gate.py")

STATE = """# STATE: {topic}

phase: {phase}

## Repos

| repo | branch | base | approved-tree |
| --- | --- | --- | --- |
| api | {branch} | abc1234 | {tree} |
"""


def sh(cwd, *args):
    out = subprocess.run(args, cwd=cwd, capture_output=True, text=True, check=True)
    return out.stdout.strip()


def make_repo(path, branch):
    os.makedirs(path)
    sh(path, "git", "init", "-q", "-b", "main")
    sh(path, "git", "-c", "user.name=t", "-c", "user.email=t@example.invalid",
       "commit", "-q", "--allow-empty", "-m", "init")
    sh(path, "git", "switch", "-q", "-c", branch)
    return sh(path, "git", "rev-parse", "HEAD^{tree}")


def gate(command=None, cwd=None, **payload):
    """Run the hook; return its decision ('allow' when it prints nothing) and the reason."""
    data = {"tool_name": "Bash", "tool_input": {"command": command}, "cwd": cwd, "permission_mode": "default"}
    data.update(payload)
    env = {k: v for k, v in os.environ.items() if k != "REX_BLOCK"}
    out = subprocess.run([sys.executable, "-B", GATE], input=json.dumps(data),
                         capture_output=True, text=True, env=env, timeout=20)
    if not out.stdout.strip():
        return "allow", ""
    hook = json.loads(out.stdout)["hookSpecificOutput"]
    return hook["permissionDecision"], hook["permissionDecisionReason"]


class Home(unittest.TestCase):
    """A workspace home `H` with one repository `H/api` on topic branch factory/t."""

    BRANCH = "factory/t"

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = os.path.join(os.path.realpath(tmp.name), "H")
        self.repo = os.path.join(self.home, "api")
        self.tree = make_repo(self.repo, self.BRANCH)
        os.makedirs(os.path.join(self.home, ".the-factory", "t"))
        with open(os.path.join(self.home, ".the-factory", "PROJECT.md"), "w") as f:
            f.write("language: en\n")
        self.state("verify", "-")

    def state(self, phase, tree):
        with open(os.path.join(self.home, ".the-factory", "t", "STATE.md"), "w") as f:
            f.write(STATE.format(topic="t", phase=phase, branch=self.BRANCH, tree=tree))

    def decision(self, command, cwd=None, **payload):
        return gate(command, cwd or self.home, **payload)[0]


class UnapprovedTopic(Home):
    def test_push_from_inside_the_repository(self):
        self.assertEqual(self.decision("git push", self.repo), "deny")
        self.assertEqual(self.decision("git push -u origin factory/t", self.repo), "deny")

    def test_push_with_git_dash_c_from_the_home(self):
        self.assertEqual(self.decision("git -C %s push" % self.repo), "deny")
        self.assertEqual(self.decision("git -C api push"), "deny")

    def test_push_after_cd_from_the_home(self):
        self.assertEqual(self.decision("cd %s && git push" % self.repo), "deny")
        self.assertEqual(self.decision("cd api && git push -u origin HEAD"), "deny")
        self.assertEqual(self.decision("cd 'api' ; git push"), "deny")
        self.assertEqual(self.decision("(cd api && git push)"), "deny")

    def test_pull_request_after_cd_from_the_home(self):
        self.assertEqual(self.decision("cd api && gh pr create --fill"), "deny")

    def test_repository_that_cannot_be_determined_is_refused(self):
        decision, reason = gate("git push", self.home)
        self.assertEqual(decision, "deny")
        self.assertIn("git -C", reason)
        self.assertEqual(self.decision('cd "$REPO" && git push'), "deny")
        self.assertEqual(self.decision("gh pr create --fill"), "deny")

    def test_task_branch_is_never_pushed(self):
        sh(self.repo, "git", "switch", "-q", "-c", "factory/t--T1")
        self.assertEqual(self.decision("git push", self.repo), "deny")

    def test_other_branch_only_asks(self):
        sh(self.repo, "git", "switch", "-q", "main")
        self.assertEqual(self.decision("git push", self.repo), "ask")
        self.assertEqual(self.decision("cd api && git push"), "ask")


class ApprovedTopic(Home):
    def setUp(self):
        super().setUp()
        self.state("approved", self.tree)

    def test_matching_tree_asks_the_human(self):
        self.assertEqual(self.decision("git push -u origin factory/t", self.repo), "ask")
        self.assertEqual(self.decision("cd api && git push"), "ask")
        self.assertEqual(self.decision("cd api && gh pr create --fill"), "ask")

    def test_changed_tree_is_refused(self):
        with open(os.path.join(self.repo, "new.txt"), "w") as f:
            f.write("later\n")
        sh(self.repo, "git", "add", "new.txt")
        sh(self.repo, "git", "-c", "user.name=t", "-c", "user.email=t@example.invalid", "commit", "-q", "-m", "more")
        self.assertEqual(self.decision("cd api && git push"), "deny")

    def test_force_push_is_refused(self):
        self.assertEqual(self.decision("git push --force origin factory/t", self.repo), "deny")

    def test_bypass_permissions_is_refused(self):
        self.assertEqual(self.decision("cd api && git push", permission_mode="bypassPermissions"), "deny")


class Agents(Home):
    AGENT = {"agent_id": "a1", "agent_type": "the-factory:implementer"}

    def test_agents_never_reach_the_remote(self):
        self.assertEqual(self.decision("git push", self.repo, **self.AGENT), "deny")
        self.assertEqual(self.decision("gh pr create", self.repo, **self.AGENT), "deny")
        self.assertEqual(self.decision("gh pr view 1", self.repo, **self.AGENT), "allow")

    def write(self, role, path):
        return gate(cwd=self.repo, tool_name="Write", tool_input={"file_path": path},
                    agent_id="a1", agent_type="the-factory:" + role)[0]

    def test_write_boundaries(self):
        factory = os.path.join(self.home, ".the-factory", "t")
        self.assertEqual(self.write("implementer", os.path.join(factory, "work", "T1-implementer.md")), "allow")
        self.assertEqual(self.write("implementer", os.path.join(factory, "STATE.md")), "deny")
        self.assertEqual(self.write("implementer", os.path.join(factory, "spec.md")), "deny")
        self.assertEqual(self.write("implementer", os.path.join(self.repo, "src", "a.py")), "allow")
        self.assertEqual(self.write("implementer", os.path.join(factory, "wt", "T1", "src", "a.py")), "allow")
        self.assertEqual(self.write("verifier", os.path.join(factory, "work", "v1-verifier.md")), "allow")
        self.assertEqual(self.write("verifier", os.path.join(self.repo, "src", "a.py")), "deny")

    def decisions(self, role, path):
        """The decision for the same path from each tool that writes a file."""
        return {tool: gate(cwd=self.repo, tool_name=tool, tool_input={key: path},
                           agent_id="a1", agent_type="the-factory:" + role)[0]
                for tool, key in (("Write", "file_path"), ("Edit", "file_path"), ("NotebookEdit", "notebook_path"))}

    def assert_refused(self, role, *paths):
        for path in paths:
            with self.subTest(role=role, path=path):
                self.assertEqual(self.decisions(role, path), dict.fromkeys(("Write", "Edit", "NotebookEdit"), "deny"))

    def records(self):
        """Files of a repository's check; the last is one of a repository whose folder is called `wt`."""
        health = os.path.join(self.home, ".the-factory", "health")
        return [os.path.join(health, *parts) for parts in (
            ("api", "state.json"), ("api", "work", "r1", "core.json"), ("wt", "work", "r1", "core.json"))]

    def test_health_reviewer_writes_nothing_anywhere(self):
        base = os.path.join(self.home, ".the-factory")
        self.assert_refused("health-reviewer", os.path.join(self.repo, "src", "a.py"), *self.records(),
                            os.path.join(base, "work", "health-api.md"),
                            os.path.join(base, "t", "work", "T1-health-reviewer.md"),
                            os.path.join(base, "t", "wt", "T1", "src", "a.py"))

    def test_health_reviewer_writes_nothing_outside_a_home(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = os.path.realpath(tmp)
            self.assert_refused("health-reviewer", os.path.join(tmp, "a.py"),
                                os.path.join(tmp, ".the-factory", "work", "a.md"))

    def test_no_agent_writes_the_health_records(self):
        for role in ("implementer", "verifier", "librarian"):
            self.assert_refused(role, *self.records())

    def test_health_records_are_refused_by_any_name(self):
        """A link to the folder, other letter case (the same folder on macOS), and a wiki set to that folder."""
        health = os.path.join(self.home, ".the-factory", "health")
        os.makedirs(health)
        link = os.path.join(self.repo, "records")
        os.symlink(health, link)
        with open(os.path.join(self.home, ".the-factory", "PROJECT.md"), "a") as f:
            f.write("wiki: .the-factory/health\n")
        self.assert_refused("implementer", os.path.join(link, "api", "state.json"),
                            os.path.join(self.home, ".the-factory", "Health", "api", "work", "r1", "core.json"))
        self.assert_refused("librarian", os.path.join(health, "api", "work", "r1", "core.json"))

    def test_a_health_folder_in_product_code_is_not_the_records(self):
        for path in (os.path.join(self.repo, "health", "a.py"),
                     os.path.join(self.home, ".the-factory", "t", "wt", "T1", "health", "a.py")):
            self.assertEqual(self.write("implementer", path), "allow")


class OutsideAHome(unittest.TestCase):
    def test_the_gate_stays_out_of_the_way(self):
        with tempfile.TemporaryDirectory() as tmp:
            self.assertEqual(gate("git push", os.path.realpath(tmp))[0], "allow")

    def test_a_broken_payload_fails_closed(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = subprocess.run([sys.executable, "-B", GATE], input="not json", capture_output=True, text=True)
            self.assertEqual(json.loads(out.stdout)["hookSpecificOutput"]["permissionDecision"], "ask")


if __name__ == "__main__":
    unittest.main()
