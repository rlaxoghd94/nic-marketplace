# Standalone agent runs

Shared by `/the-factory:simplify`, `/the-factory:verify`, `/the-factory:risk`, `/the-factory:critique` and `/the-factory:check-health`. These run one agent outside the pipeline. They need no `init`, read no `STATE.md`, and write nothing under `.the-factory/`. Their results are not approval records.

The one exception is `/the-factory:check-health`: with a home, its script writes the ledger `.the-factory/HEALTH.md` and its files are in `.the-factory/work/`. It uses only Language, Repository, Panes and Relaying the result from this file.

## Language

If a factory home is found (the nearest ancestor with `.the-factory/PROJECT.md`, or the path in `<git-common-dir>/info/the-factory-home`), use its `language`. Otherwise answer in the language the human is writing in.

## Arguments

Besides what the calling skill requires (a spec or document), each remaining word is exactly one of:

- a target keyword or range (see Target);
- a path to an existing directory, which selects the repository (see Repository).

A word that is neither is not guessed at: show the skill's usage line and stop. A directory is never treated as a target, and a target is never looked up as a path.

## Repository

The repository is the one containing the directory given as an argument, or, when none is given, the current directory: `git -C <dir> rev-parse --show-toplevel`. The directory may be a worktree; then that worktree is the working copy to look at, with its own uncommitted changes and its own branch. Use the physical path (`cd <dir> && pwd -P`) as `Work dir`, and run every git command for the target as `git -C <Work dir> ...`.

If neither the argument nor the current directory is inside a repository, tell the human to give a repository path or run the command from inside one, and stop.

## Target

A target names the change to look at. Resolve it from the argument:

| Argument | Meaning | Diff command |
| --- | --- | --- |
| `uncommitted` | everything not yet committed: staged, unstaged, and new files git does not track yet | `git diff HEAD`, plus the new files |
| `staged` | what is in the index | `git diff --cached` |
| `branch` | commits on this branch since it left the default branch | `git diff $(git merge-base HEAD <default-branch>)..HEAD` |
| `<a>..<b>` | an explicit range | `git diff <a>..<b>` |
| none | `uncommitted` if `git status --porcelain` shows anything, otherwise `branch` | |

Find `<default-branch>` from the profile if there is one, otherwise from `git symbolic-ref refs/remotes/origin/HEAD`, otherwise ask.

**New files.** `git diff HEAD` does not show files git is not tracking, and a change is often mostly new files. For an `uncommitted` target, list them with `git ls-files --others --exclude-standard` and pass them in the brief as `New files:`. They are part of the change in full. Nothing has to be staged or committed for a standalone run, and you never ask the human to stage anything so that an agent can see it.

The one exception is `/the-factory:simplify`, which edits files: untracked files cannot be covered by its snapshot, so it leaves them out, names them, and says that `git add` brings them in.

The target is empty only when the diff is empty and there are no new files. Then say so and stop.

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
New files: <paths, for an uncommitted target; omit if none>
Project profile: <path>        (or)        Checks: <...>
```

Add only the inputs the calling skill lists. Agents are addressed as `the-factory:<role>`.

## Panes

When the gate refuses the Agent tool because the session runs inside rex, run the agent in a pane as `${CLAUDE_PLUGIN_ROOT}/skills/run/reference/panes.md` describes, so the human can watch it. Replace the brief's first line with `Work file: H/.the-factory/work/standalone-<role>.md`, put the brief file next to it, and wait on that work file. There is no `STATE.md` to record the pane in: close it as soon as the work file is read, then delete both files. `/the-factory:check-health` names its files itself and keeps them, and the pane, until `health.py save` has succeeded: until then the work file is the only copy of the result. The gate goes by the session's folder, not by the repository you look at: it refuses when that folder is under a home or in a registered repository, and `H` is that home. In any other folder, outside rex, or with `panes: off`, it does not refuse and the Agent tool is used. `/the-factory:check-health` uses the home of the repository it checks instead, and opens no pane when that has none.

## Relaying the result

Show the agent's result to the human as it came back: tables, verdicts, locations and commands unchanged. You may add a short lead-in saying what was looked at. Do not act on the findings, do not commit, stage or push, and do not start another agent unless the human asks.
