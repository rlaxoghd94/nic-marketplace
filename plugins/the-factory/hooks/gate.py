#!/usr/bin/env python3
"""PreToolUse gate for the-factory.

1. Remote gate: `git push` and state-changing `gh` commands never run without a
   human decision. Main session -> permission prompt ("ask"); bypassPermissions
   mode -> deny, because a prompt is not guaranteed there; any subagent, and any
   the-factory agent running as its own session (a herdr pane), -> deny.
2. Write boundaries for the-factory subagents: inside `.the-factory/` they may
   write only under a `work/` directory, and the read-only roles may not write
   anywhere else.

The gate is active when the working directory is under a factory home (a folder
holding `.the-factory/`), when it is inside a repository that `init` registered
(marker file `<git-common-dir>/info/the-factory-home`, which also covers symlinked
workspace members and their worktrees), and for every the-factory subagent
wherever it runs. It is a guard against mistakes, not a sandbox: pair it with
branch protection on the remote.
"""
import json
import os
import re
import subprocess
import sys

PLUGIN = "the-factory"
READ_ONLY_ROLES = {"explorer", "spec-critic", "planner", "verifier", "risk-reviewer"}

GIT_PUSH = re.compile(r"\bgit\b(?:\s+(?:-[cC]\s+\S+|-{1,2}[\w-]+(?:=\S+)?))*\s+push\b")
GH_GROUP = re.compile(
    r"\bgh\s+(pr|release|repo|workflow|issue|api|run|gist|secret|variable|label|cache|ruleset)\b\s*(\S+)?"
)
GH_READ_VERBS = {"view", "list", "status", "diff", "checks", "watch", "download"}


def decide(decision, reason):
    print(json.dumps({"hookSpecificOutput": {
        "hookEventName": "PreToolUse",
        "permissionDecision": decision,
        "permissionDecisionReason": reason,
    }}))
    sys.exit(0)


def factory_root(cwd):
    path = os.path.abspath(cwd or ".")
    while True:
        if os.path.isdir(os.path.join(path, ".the-factory")):
            return path
        parent = os.path.dirname(path)
        if parent == path:
            break
        path = parent
    try:  # registered repository: workspace member reached by its real path, or one of its worktrees
        common = subprocess.run(
            ["git", "-C", cwd or ".", "rev-parse", "--path-format=absolute", "--git-common-dir"],
            capture_output=True, text=True, timeout=5,
        ).stdout.strip()
        marker = os.path.join(common, "info", "the-factory-home")
        if common and os.path.isfile(marker):
            return open(marker).read().strip() or os.path.dirname(common)
    except Exception:
        pass
    return None


def remote_action(command):
    if GIT_PUSH.search(command):
        return "git push"
    for match in GH_GROUP.finditer(command):
        group, verb = match.group(1), (match.group(2) or "")
        if group == "api" or verb not in GH_READ_VERBS:
            return ("gh %s %s" % (group, verb)).strip()
    return None


def main():
    data = json.load(sys.stdin)
    tool = data.get("tool_name", "")
    tool_input = data.get("tool_input") or {}
    agent_type = data.get("agent_type") or ""
    in_subagent = bool(data.get("agent_id"))
    role = agent_type.split(":")[-1] if agent_type.startswith(PLUGIN + ":") else None

    if not role and not factory_root(data.get("cwd")):
        return  # not a factory project: stay out of the way

    if tool == "Bash":
        action = remote_action(tool_input.get("command") or "")
        if not action:
            return
        if in_subagent or role:  # a role also covers an agent running as its own session in a herdr pane
            decide("deny", "the-factory: agents never touch the remote (%s). Report back instead." % action)
        if data.get("permission_mode") == "bypassPermissions":
            decide("deny", "the-factory: %s needs a human decision, and bypassPermissions mode cannot "
                           "guarantee a prompt. Switch permission mode or run it yourself." % action)
        decide("ask", "the-factory: %s sends work to the remote. A human must confirm it was reviewed." % action)

    if role:
        path = tool_input.get("file_path") or tool_input.get("notebook_path") or ""
        norm = os.path.abspath(path).replace(os.sep, "/")
        marker = "/.the-factory/"
        segments = norm.split(marker, 1)[1].split("/") if marker in norm else []
        if "wt" in segments:  # task worktrees live in .the-factory/<topic>/wt/<task>/: that is product code
            segments = []
        if segments:
            if "work" not in segments[:-1]:
                decide("deny", "the-factory: subagents write only their work file under .the-factory/**/work/. "
                               "Spec, state and reports belong to the orchestrator.")
        elif role in READ_ONLY_ROLES:
            decide("deny", "the-factory: %s is a read-only role; it writes nothing but its work file." % role)


if __name__ == "__main__":
    try:
        main()
    except SystemExit:
        raise
    except Exception as exc:  # fail closed: a broken gate must not silently allow
        decide("ask", "the-factory gate failed (%s); confirm this action manually." % exc)
