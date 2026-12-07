---
name: simplify
description: Run the-factory's simplifier on its own, outside the pipeline - reduce your uncommitted changes, staged changes, or a branch's diff without changing behaviour. Use /the-factory:simplify [path] [uncommitted|staged|branch|a..b]. Needs no init.
argument-hint: "[path] [uncommitted|staged|branch|a..b]"
disable-model-invocation: true
---

Arguments: `$ARGUMENTS`

Usage: `/the-factory:simplify [path] [uncommitted|staged|branch|a..b]`. `path` is a repository or worktree directory; without it the current directory is used. If the argument is `help`, or a word is neither a target nor an existing directory, show this line with one example and stop.

Read `${CLAUDE_PLUGIN_ROOT}/reference/standalone.md` first; it defines the repository, the target, the checks and the brief.

## Steps

1. Resolve the repository, the target and the checks. Untracked files are out of scope here (see New files in the reference): name them, and if nothing else is left in the target, say so and stop.
2. **Protect unfinished work.** For `uncommitted` or `staged`: run `git stash create` and keep the hash it prints. This records the tracked working tree and index without changing either. Tell the human the hash before dispatching, and that `git restore --source=<hash> --worktree -- .` puts the tracked files back as they are now.
3. **A `branch` or range target must be committed work.** If the working tree has changes to tracked files, stop and ask whether they meant `uncommitted`: the simplifier commits on this branch for those targets and would do so on top of unfinished work.
4. Pick the method: the `simplify` slot from the profile if there is one; otherwise an installed skill whose name after the last `:` is `ponytail-review`; otherwise `none`.
5. Dispatch `the-factory:simplifier` with the brief plus `Simplify skill: <name or none>` and `Target` in the simplifier's form (`uncommitted`, `staged`, or `range <base>..<head>`).
6. Relay the result. Then state where the changes are: for `uncommitted` and `staged`, in the working tree, unstaged, reviewable with `git diff`; for a range, as `factory(simplify)` commits on the current branch. Repeat the snapshot hash and the restore command.

Done when the human has the simplifier's Applied, Skipped and Suspected bugs lists, knows whether checks ran, and has the restore command if a snapshot was taken.
