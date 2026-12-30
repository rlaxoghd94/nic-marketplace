# Standalone agent runs

Shared by `/the-factory:simplify`, `/the-factory:verify`, `/the-factory:risk`, `/the-factory:critique` and `/the-factory:check-health`. These run agents outside the pipeline, one at a time except for `/the-factory:check-health`. They need no `init`, read no `STATE.md`, and write nothing under `.the-factory/`. Their results are not approval records.

The one exception is `/the-factory:check-health`. It starts several health-reviewers, up to six at the same time, and its script `health.py` writes below `.the-factory/`:

- `HEALTH.md`: the ledger, with the open and the ignored items;
- `health/<repo>/`: what later checks build on: the map of the project (`map.md`), a summary of each reviewed group of files (`units/`) and the state of the review (`state.json`). While a command of `health.py` runs, the file `lock` is there too, and another one for the same repository is refused;
- `work/health-<repo>/`: the briefs and work files of the check that is running. `health.py save` removes this folder.

With a home these are in the home's `.the-factory/`, otherwise in a `.the-factory` folder inside a temporary folder. It uses only Language, Repository, Panes and Relaying the result from this file.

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

When the gate refuses the Agent tool because the session runs inside rex, run the agent in a pane as `${CLAUDE_PLUGIN_ROOT}/skills/run/reference/panes.md` describes, so the human can watch it. Replace the brief's first line with `Work file: H/.the-factory/work/standalone-<role>.md`, put the brief file next to it, and wait on that work file. There is no `STATE.md` to record the pane in: close it as soon as the work file is read, then delete both files. The gate goes by the session's folder, not by the repository you look at: it refuses when that folder is under a home or in a registered repository, and `H` is that home. In any other folder, outside rex, or with `panes: off`, it does not refuse and the Agent tool is used.

`/the-factory:check-health` differs in three points:

- `health.py` names the brief and the work file of each task and deletes both once it has taken the result. Do not delete them yourself.
- Close an agent's pane right after `health.py take` has taken its result or recorded its task as failed, without waiting for `health.py save`. After a first refusal keep the pane open: the correction is asked for there.
- Whether it runs in panes depends on the gate alone, as above. That can also be the case for a repository without a home; its files are then in the temporary `.the-factory` folder.

## Relaying the result

Show the agent's result to the human as it came back: tables, verdicts, locations and commands unchanged. You may add a short lead-in saying what was looked at. Do not act on the findings, do not commit, stage or push, and do not start another agent unless the human asks.
