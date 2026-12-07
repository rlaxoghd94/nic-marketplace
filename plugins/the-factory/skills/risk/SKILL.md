---
name: risk
description: Run the-factory's risk reviewer on its own, outside the pipeline - review a diff for access control, secrets, untrusted input, data migration, exposure, dependency and rollback risk. Use /the-factory:risk [path] [uncommitted|staged|branch|a..b]. Needs no init.
argument-hint: "[path] [uncommitted|staged|branch|a..b]"
disable-model-invocation: true
---

Arguments: `$ARGUMENTS`

Usage: `/the-factory:risk [path] [uncommitted|staged|branch|a..b]`. `path` is a repository or worktree directory; without it the current directory is used. If the argument is `help`, or a word is neither a target nor an existing directory, show this line with one example and stop.

Read `${CLAUDE_PLUGIN_ROOT}/reference/standalone.md` first; it defines the repository, the target and the brief. Checks are not needed: the risk reviewer runs nothing.

## Steps

1. Resolve the repository and the target.
2. Dispatch `the-factory:risk-reviewer` with the brief. If the human said what the change is for, add it as one line, `Purpose: <their words>`; otherwise leave it out.
3. Relay the result with findings, locations and confidence unchanged, and its list of checks only a human can do.

Done when the human has the findings by severity, or the statement that the diff touches none of the reviewed categories.
