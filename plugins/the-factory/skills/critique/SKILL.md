---
name: critique
description: Run the-factory's spec critic on its own, outside the pipeline - find gaps, contradictions and unverifiable acceptance criteria in a spec or design document, each phrased as a question with a recommended answer. Use /the-factory:critique <document path or topic>. Needs no init.
argument-hint: "<document path | topic> [path]"
disable-model-invocation: true
---

Arguments: `$ARGUMENTS`

Usage: `/the-factory:critique <document path | topic> [path]`. `path` is a repository or worktree directory whose code the document is checked against; without it the current directory is used. If the argument is `help`, or no document is given, or it cannot be found, show this line with one example and stop.

Read `${CLAUDE_PLUGIN_ROOT}/reference/standalone.md` first; it defines the language, the repository and the brief. A target and checks are not needed.

## Steps

1. **Find the document.** The argument is a file path. If no such file exists and a factory home has `.the-factory/<argument>/spec.md`, use that.
2. Dispatch `the-factory:spec-critic` with the brief plus `Spec: <absolute path>`, and `Repo` and `Work dir` when a repository was given or the current directory is inside one, so that it can check the document's claims against the code.
3. Relay the findings unchanged, in severity order.
4. Do not edit the document. If it is a factory topic's spec, say that `/the-factory:spec <topic>` is where the answers get applied.

Done when the human has every finding as a question with a recommended answer, or the statement that nothing was found at a given severity.
