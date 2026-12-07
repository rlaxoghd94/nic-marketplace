# Standalone agent runs

Shared by `/the-factory:simplify`, `/the-factory:verify`, `/the-factory:risk` and `/the-factory:critique`. These run one agent outside the pipeline. They need no `init`, read no `STATE.md`, and write nothing under `.the-factory/`. Their results are not approval records.

## Language

If a factory home is found (the nearest ancestor with `.the-factory/PROJECT.md`, or the path in `<git-common-dir>/info/the-factory-home`), use its `language`. Otherwise answer in the language the human is writing in.

## Repository

The repository is the one containing the current directory: `git rev-parse --show-toplevel`. Use its physical path (`pwd -P`). If the current directory is not inside a repository, tell the human to run the command from inside one, and stop.

## Target

A target names the change to look at. Resolve it from the argument:

| Argument | Meaning | Diff command |
| --- | --- | --- |
| `uncommitted` | everything not yet committed, staged or not | `git diff HEAD` |
| `staged` | what is in the index | `git diff --cached` |
| `branch` | commits on this branch since it left the default branch | `git diff $(git merge-base HEAD <default-branch>)..HEAD` |
| `<a>..<b>` | an explicit range | `git diff <a>..<b>` |
| none | `uncommitted` if `git status --porcelain` shows changes to tracked files, otherwise `branch` | |

Find `<default-branch>` from the profile if there is one, otherwise from `git symbolic-ref refs/remotes/origin/HEAD`, otherwise ask.

If the diff is empty, say so and stop. Untracked files are never part of a target; if `git ls-files --others --exclude-standard` lists any, name them and say that `git add` brings them in.

## Checks

The commands an agent runs to see whether the code still works.

1. A factory home with a profile row for this repository: the agent reads them there; pass `Project profile` in the brief.
2. Otherwise find them yourself in the CI configuration, task runner or manifest (`Makefile`, `package.json`, `pyproject.toml`, `build.gradle.kts`, ...) and pass them as `Checks: format=<cmd>; lint=<cmd>; test=<cmd>; build=<cmd>`, leaving out what you did not find.
3. Nothing found: pass `Checks: none` and tell the human that nothing will be run to confirm the result.

Do not invent a command from what is typical for the stack.

## Brief

```
Standalone run. No Work file: reply with the full result.
Language: <en|ko>
Repo: <name>    Work dir: <physical path>
Target: <uncommitted | staged | range a..b>    Diff command: <command>
Project profile: <path>        (or)        Checks: <...>
```

Add only the inputs the calling skill lists. Agents are addressed as `the-factory:<role>`.

## Relaying the result

Show the agent's result to the human as it came back: tables, verdicts, locations and commands unchanged. You may add a short lead-in saying what was looked at. Do not act on the findings, do not commit, stage or push, and do not start another agent unless the human asks.
