#!/usr/bin/env python3
"""PreToolUse gate for the-factory.

1. Remote gate: `git push` and state-changing `gh` commands never run without a
   human decision. Main session -> permission prompt ("ask"); bypassPermissions
   mode -> deny, because a prompt is not guaranteed there; any subagent, and any
   the-factory agent running as its own session (a rex pane), -> deny.
   A push or pull request from a topic's branch is checked against the record
   first: unless that topic is `approved` and the branch's tree is the tree the
   human approved, it is denied in every mode. Task branches and force pushes
   of a topic branch are always denied. The repository is taken from `git -C`,
   else the `cd` chain before the command, else the working directory; when
   that is not a repository (a workspace home), the command is denied.
2. Write boundaries for the-factory subagents: inside `.the-factory/` they may
   write only under a `work/` directory, and the read-only roles may not write
   anywhere else. The librarian may also write inside the wiki. The
   health-reviewer may not write any file, and no the-factory subagent may write
   below `.the-factory/health/`: only the scripts keep those records. This covers
   the file tools (Write, Edit, NotebookEdit), not a write through Bash.
3. Panes: when the main session runs inside rex and the home's `panes` is not
   `off`, a the-factory agent may not be started with the Agent tool; it goes to
   a rex pane. Outside rex nothing is enforced and agents run in-process.
4. Topic record: in a topic of the new format (`format: 2` in STATE.md) only
   scripts/ledger.py writes STATE.md and events.jsonl. Edit, Write and MultiEdit
   on those two files are denied for the main session and every agent. The file's
   path decides, wherever the session works. A write through Bash is not stopped.

Rules 1 to 3 are active when the working directory is under a factory home (a folder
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
LEDGER = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "scripts", "ledger.py")
READ_ONLY_ROLES = {"explorer", "spec-critic", "planner", "verifier", "risk-reviewer", "ui-reviewer", "designer", "librarian"}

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


def setting(home, key):
    """Value of a `key: value` line in the home's PROJECT.md, or ''."""
    try:
        for line in open(os.path.join(home, ".the-factory", "PROJECT.md"), encoding="utf-8", errors="replace"):
            if line.startswith(key + ":"):
                return line.split(":", 1)[1].strip()
    except OSError:
        pass
    return ""


def wiki_dir(home):
    """The folder the librarian may write: PROJECT.md's `wiki:` line, relative to the home."""
    value = setting(home, "wiki") or ".the-factory/wiki"
    return os.path.realpath(os.path.join(home, os.path.expanduser(value)))


def in_health_records(path):
    """Whether path is below a home's `.the-factory/health/`, by its own name or through a link.

    Letter case is ignored, as macOS does. Only the first `.the-factory/` counts: a later one is in a task worktree.
    """
    for name in (os.path.abspath(path), os.path.realpath(path)):
        _, _, inside = name.replace(os.sep, "/").lower().partition("/.the-factory/")
        if inside.split("/")[0] == "health":
            return True
    return False


def new_format(topic_dir):
    """Whether a topic is in the new format, by the same rule as ledger.py's format_of."""
    try:
        with open(os.path.join(topic_dir, "STATE.md"), encoding="utf-8", errors="replace") as f:
            for line in f:
                if line.startswith("## "):
                    break
                if line.startswith("format:"):
                    return line.split(":", 1)[1].strip() == "2"
        return False
    except FileNotFoundError:
        return os.path.exists(os.path.join(topic_dir, "events.jsonl"))


def in_topic_record(path, cwd):
    """Whether path is the STATE.md or events.jsonl of a new-format topic, by its own name or through a link.

    Letter case is ignored, as macOS does.
    """
    path = os.path.join(cwd or ".", os.path.expanduser(path))
    for name in (os.path.abspath(path), os.path.realpath(path)):
        topic_dir, base = os.path.split(name)
        if (base.lower() in ("state.md", "events.jsonl")
                and os.path.basename(os.path.dirname(topic_dir)).lower() == ".the-factory"
                and new_format(topic_dir)):
            return True
    return False


def pane_required(home, tool_input):
    """Reason to refuse an in-process the-factory agent, or None. Only ever a reason inside a working rex."""
    if not str(tool_input.get("subagent_type") or "").startswith(PLUGIN + ":"):
        return None
    if not os.environ.get("REX_BLOCK") or setting(home, "panes") == "off":
        return None
    try:
        if subprocess.run(["rex", "whoami", "--json"], capture_output=True, timeout=3).returncode != 0:
            return None
    except Exception:
        return None  # no usable rex: a pane cannot be opened, so do not block the work
    return ("this session runs inside rex, so the-factory agents start in rex panes, not with the Agent tool. "
            "Read %s and start this agent in a pane with the "
            "same brief. To run in-process instead, a human sets `panes: off` in PROJECT.md"
            % os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                           "skills", "run", "reference", "panes.md"))


GIT_DIR_ARG = re.compile(r"\bgit\s+-C\s+(\"[^\"]+\"|'[^']+'|\S+)")
CHDIR = re.compile(r"(?:^|&&|\|\||[;(|{])\s*(?:cd|pushd)\s+(\"[^\"]+\"|'[^']+'|[^\s;&|)]+)")
FORCE = re.compile(r"\s(--force\b|--force-with-lease\b|-f\b|\+\S)")


def git(repo, *args):
    out = subprocess.run(["git", "-C", repo, *args], capture_output=True, text=True, timeout=5)
    return out.stdout.strip() if out.returncode == 0 else ""


def topic_rows(home):
    """Yield (topic, phase, branch, approved_tree) for every Repos row of every topic."""
    base = os.path.join(home, ".the-factory")
    for topic in sorted(os.listdir(base)):
        state = os.path.join(base, topic, "STATE.md")
        if not os.path.isfile(state):
            continue
        phase, in_repos = "", False
        for line in open(state, encoding="utf-8", errors="replace"):
            line = line.strip()
            if line.startswith("phase:"):
                phase = line.split(":", 1)[1].strip()
            elif line.startswith("## "):
                in_repos = line == "## Repos"
            elif in_repos and line.startswith("|"):
                cells = [c.strip() for c in line.strip("|").split("|")]
                if len(cells) >= 4 and cells[1] not in ("branch", "") and not set(cells[1]) <= set("-: "):
                    yield topic, phase, cells[1], cells[3]


def target_repo(command, cwd):
    """The directory the remote command runs in: `git -C <dir>`, else the `cd` chain before it, else cwd."""
    match = GIT_DIR_ARG.search(command)
    if match:
        return os.path.join(cwd or ".", os.path.expanduser(match.group(1).strip("\"'")))
    action = GIT_PUSH.search(command) or GH_GROUP.search(command)
    path = cwd or "."
    for step in CHDIR.finditer(command[:action.start()] if action else command):
        path = os.path.join(path, os.path.expanduser(step.group(1).strip("\"'")))
    return path


def approval_problem(home, command, cwd):
    """None if this command does not concern a topic branch or the approval holds; else the reason to deny."""
    repo = target_repo(command, cwd)
    rows = list(topic_rows(home))
    if rows and not git(repo, "rev-parse", "--git-dir"):
        # A workspace home is not a repository. Without knowing which one this runs in, the branch
        # cannot be checked against the record, so it is refused instead of left to a prompt.
        return ("cannot tell which repository this runs in (%s is not one), so the branch cannot be checked "
                "against what a human approved. Name it: `git -C <repository> ...`, or `cd <repository> && ...`"
                % repo)
    current = git(repo, "branch", "--show-current")
    branches = {row[2] for row in rows}
    words = set(re.split(r"[\s:\"'+]+", command))
    for branch in branches:
        if any(name.startswith(branch + "--") for name in words | {current}):
            return "task branches of topic branch %s are never pushed" % branch
    concerned = {b for b in branches if b == current or b in words}
    for branch in sorted(concerned):
        if GIT_PUSH.search(command) and FORCE.search(command):
            return "a topic branch (%s) is never force-pushed" % branch
        tree = git(repo, "rev-parse", branch + "^{tree}")
        if not tree:
            return "cannot read the tree of %s in %s" % (branch, repo)
        mine = [(t, phase, approved) for t, phase, b, approved in rows if b == branch]
        if not any(phase == "approved" and approved == tree for _, phase, approved in mine):
            topic = mine[0][0]
            return ("%s belongs to topic '%s', and its current content is not what a human approved "
                    "(phase %s). Run /the-factory:run %s and approve the result first"
                    % (branch, topic, mine[0][1] or "unknown", topic))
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

    if tool in ("Edit", "Write", "MultiEdit") and in_topic_record(tool_input.get("file_path") or "", data.get("cwd")):
        decide("deny", "the-factory: only ledger.py writes STATE.md and events.jsonl of this topic. The main session "
                       "runs `python3 %s <command> <home> <topic>` (--help lists the commands); an agent reports "
                       "back instead." % LEDGER)

    if not role and not factory_root(data.get("cwd")):
        return  # not a factory project: stay out of the way

    if tool in ("Agent", "Task"):
        home = factory_root(data.get("cwd"))
        if home and not in_subagent and not role:
            reason = pane_required(home, tool_input)
            if reason:
                decide("deny", "the-factory: " + reason + ".")
        return

    if tool == "Bash":
        action = remote_action(tool_input.get("command") or "")
        if not action:
            return
        if in_subagent or role:  # a role also covers an agent running as its own session in a rex pane
            decide("deny", "the-factory: agents never touch the remote (%s). Report back instead." % action)
        home = factory_root(data.get("cwd"))
        if home and (action == "git push" or action.startswith("gh pr")):
            problem = approval_problem(home, tool_input.get("command") or "", data.get("cwd"))
            if problem:
                decide("deny", "the-factory: %s refused: %s." % (action, problem))
        if data.get("permission_mode") == "bypassPermissions":
            decide("deny", "the-factory: %s needs a human decision, and bypassPermissions mode cannot "
                           "guarantee a prompt. Switch permission mode or run it yourself." % action)
        decide("ask", "the-factory: %s sends work to the remote. A human must confirm it was reviewed." % action)

    if role:
        path = tool_input.get("file_path") or tool_input.get("notebook_path") or ""
        if role == "health-reviewer":
            decide("deny", "the-factory: health-reviewer writes no file. Send the result with the submit command "
                           "you were given.")
        if in_health_records(path):
            decide("deny", "the-factory: only the scripts write the records under .the-factory/health/.")
        if role == "librarian":
            home = factory_root(data.get("cwd"))
            if home and (os.path.realpath(path) + os.sep).startswith(wiki_dir(home) + os.sep):
                return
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
