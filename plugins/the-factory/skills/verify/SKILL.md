---
name: verify
description: Run the-factory's verifier on its own, outside the pipeline - check the current change against a spec document by executing each acceptance criterion, and get a verdict with evidence per criterion. Use /the-factory:verify <spec path or topic> [uncommitted|staged|branch|a..b]. Needs no init.
argument-hint: "<spec path | topic> [path] [uncommitted|staged|branch|a..b]"
disable-model-invocation: true
---

Arguments: `$ARGUMENTS`

Usage: `/the-factory:verify <spec path | topic> [path] [uncommitted|staged|branch|a..b]`. `path` is a repository or worktree directory; without it the current directory is used. If the argument is `help`, or no spec is given, or the spec cannot be found, or a later word is neither a target nor an existing directory, show this line with one example and stop. Do not go looking for a document that might be the spec.

Read `${CLAUDE_PLUGIN_ROOT}/reference/standalone.md` first; it defines the repository, the target, the checks and the brief.

## Steps

1. **Find the spec.** The first argument is a file path; it does not have to be inside the repository being verified. If no such file exists and a factory home has `.the-factory/<argument>/spec.md`, use that.
2. Resolve the repository, the target and the checks.
3. Dispatch `the-factory:verifier` with the brief plus `Spec: <absolute path>`. Give it nothing else: not your reading of the change, not what was said in this conversation about whether it works.
4. Relay the result with the verdict table unchanged.
5. If the verifier stopped without a verdict table (it has a turn limit), say so and relay what it did return; do not start it again unasked.
6. Say plainly that this run recorded nothing: it is not a factory approval, and a topic's `STATE.md` and reports are as they were.

Done when the human has one verdict per criterion with its evidence, the full-check results, and the list of anything `UNVERIFIED`.
