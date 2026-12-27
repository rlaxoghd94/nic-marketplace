# Phases: plan, build, simplify, verify

Goal of these phases: the spec implemented on one local topic branch per repository, reduced, and judged by an agent that did not build it.

`<repo>` below always means the repository's physical path from PROJECT.md. The topic branch is `<branch-prefix><topic>` in every repository.

## 1. Plan (`phase: plan`)

- **Scale S**: write one row yourself: `T1`, the repository, all requirement IDs, `implementer`, `sonnet/high`, owns = the files the explorer identified and the test paths that go with them (the task gate rejects a change outside `owns`), `parallel: no`. Its brief names, per AC, the entry point an acceptance test drives (a command, endpoint, page or public function, usually the one in the AC's `verify`) and what it observes there; the implementer writes those tests before the code.
- **Scale M or L**: dispatch the planner (at scale L with `model: fable` and `effort: high`; at M its own default). Copy its Tasks table into `STATE.md` unchanged.
- `SPEC-GAP` from the planner: set `phase: interview`, list the gaps in `STATE.md`'s `next` line, tell the human to run `/the-factory:spec <topic>` to settle them, and stop.
- **Re-plan** (after feedback, a spec change or a merge conflict): give the planner the current table and the cause. Merged tasks keep their IDs and stay `done`; replaced tasks become `retired`.

Then, at every scale and after every re-plan, run the gate:

```sh
python3 "${CLAUDE_PLUGIN_ROOT}/scripts/check.py" <H> <topic> plan
```

It exits 0 when every AC of the spec is covered by a task that is not retired, every task names one registered repository and the files it owns, `after` points at tasks that exist, no two `parallel: yes` tasks of one repository may own the same file, and an implementer that shares an AC with a test-writer of its repository comes after it and owns none of its test paths: acceptance tests are written first. Each printed line names one defect. Send the lines to the planner once (at scale S, fix your own row); if the gate still fails, stop and put them to the human. You do not start a task on a plan that fails it.

Note the planner's `risk-review` answer in `LOG.md`.

## 2. Branches

For each repository that has a task and no row in the Repos table yet: its working tree must be clean (if not, stop and ask the human). Then `git -C <repo> switch -c <topic branch>` from its current HEAD, and add the row with `branch` and `base` (the commit it was cut from). `base` never changes afterwards.

**Baseline.** Before any task runs in that repository, run its profile `lint`, `test` and `build` commands once at `base`, each with its output sent to a file under `work/` so that it stays out of your context; you need only the exit codes. If all pass, there is no baseline file. If any fails, write `<topic>/baseline-<repo>.md`: one line per failing command, and under it the names of the failing tests or the last 20 lines of output. Tell the human in one line that the repository was already failing there, and go on. The baseline is written once and never updated.

**Screen baseline.** If the repository has a row in PROJECT.md's UI table with a `serve` command and a `url`, also record what its screens already get wrong, so that the ui-reviewer can tell old findings from new ones:

```sh
node "${CLAUDE_PLUGIN_ROOT}/scripts/ui_probe.cjs" --cwd <repo> --serve "<serve>" --url <url> --pages <pages> --widths <widths> --out H/.the-factory/<topic>/ui-baseline-<repo> --no-shots
```

It starts the app, measures, and stops it. Exit 0 leaves `ui-baseline-<repo>/probe.json`; you do not read it. Exit 3 (no Playwright or browser) or 4 (the app did not come up): put the printed line in `LOG.md` and go on without a screen baseline. Like the other baseline, it is taken once.

Set `phase: build`.

## 3. Build in waves

Repeat until every task is `done` and merged:

1. A wave is every `todo` task whose `after` tasks are merged. `after` may point at a task in another repository.
2. For each task in the wave decide where it works:
   - It is the only task of the wave in its repository: it works in `<repo>` itself, on the topic branch.
   - Otherwise: `git -C <repo> worktree add H/.the-factory/<topic>/wt/<id> -b <topic branch>--<id> <topic branch>`, and it works there.
3. Dispatch the wave in one message, as `reference/dispatch.md` describes.
4. Handle each return (`dispatch.md`, Returns). A task is `done` only when the task gate there exits 0, and only a `done` task is merged.
5. For each task that used a worktree, in task-ID order: `git -C <repo> merge --no-ff <topic branch>--<id>`, then `git -C <repo> worktree remove H/.the-factory/<topic>/wt/<id>` and `git -C <repo> branch -d <topic branch>--<id>`. Mark `merged: yes`. A task that worked on the topic branch directly is merged as soon as it is `done`.
6. A merge conflict means the plan gave two tasks the same ground. Run `git -C <repo> merge --abort` and send the conflict to the planner. Do not resolve it yourself.

### Integration check

When the last task is merged, run each changed repository's profile `test` and `build` commands once on the topic branch, output to a file under `work/` as for the baseline. A failure that is not in that repository's baseline goes back to step 3 as a fix task (step 6 says how a fix task is written) without touching `fix-round` and without dispatching the verifier: a verifier is not spent on a tree that does not build. Do this at most twice per attempt; if it still fails, go on and let the verifier record it.

## 4. Simplify (`phase: simplify`)

Skip if the `simplify` slot is `off`. Otherwise dispatch one simplifier per repository in the Repos table, in one message, each on that repository's `base..HEAD` with the resolved skill name or `none`. Their `Suspected bugs` are not fixed here; carry them into the report.

## 5. Verify (`phase: verify`)

Record each repository's current HEAD. In one message, dispatch:

- one verifier, always, with every repository's range;
- one risk-reviewer, if the planner said `risk-review: yes`, or `git -C <repo> diff --name-only <base>..HEAD` in any repository shows auth, secrets, input handling, schema or migration, deployment or network configuration, or dependency manifests.

- one ui-reviewer, if `git -C <repo> diff --name-only <base>..HEAD -- <ui-paths>` prints a file for any repository with a row in PROJECT.md's UI table. Write each glob of `ui-paths` as its own `':(glob)<pattern>'` pathspec. It gets only the repositories whose UI paths changed.

Give them only what `dispatch.md` allows. Each verification uses a new verifier and a new ui-reviewer; never continue an earlier one.

## 6. Act on the verdict

Before anything else, run the gate:

```sh
python3 "${CLAUDE_PLUGIN_ROOT}/scripts/check.py" <H> <topic> verify
```

It prints `ok` and exits 0 when the verifier's file is finished, gives every AC of the spec exactly one verdict, carries a `STATUS` that agrees with its rows, and judged the current tip of each repository's topic branch (the branch in `STATE.md`'s Repos table, wherever it is checked out). Any other exit means the verifier's result is not usable, whatever its `STATUS` says; each printed line names one reason. Then dispatch one fresh verifier with the same inputs and run the gate again. If it fails a second time, stop and put the printed lines to the human. This spends no fix round, and you never edit the verifier's file to make the gate pass.

If a ui-reviewer was dispatched, run its gate too:

```sh
python3 "${CLAUDE_PLUGIN_ROOT}/scripts/check.py" <H> <topic> ui
```

It exits 0 when the ui-reviewer's file is finished, gives each of its ten checks one verdict, has a finding behind every `FAIL`, compared the screens with the approved mock when the spec names one, and judged the current tip of the branches it names. On any other exit, dispatch one fresh ui-reviewer and run it again; a second failure goes into the report as "screen review not usable" with the printed lines, and the verifier's verdict stands on its own.

With the gates passing:

- Verifier `PASS`, no `HIGH` risk finding and no ui-reviewer `FAIL`: set `phase: report` and read `report.md`.
- Any `FAIL`, scope creep, `HIGH` risk finding, or ui-reviewer finding: first label each item, and write the labels to `LOG.md`. A ui-reviewer finding is one `F<n>` entry of its `Findings`; its `Pre-existing` and `Looks` lines are never items.
  - `SPEC`: the spec's verify method cannot run or contradicts another requirement, or the item can only be settled by a decision the spec does not contain. No fix round is spent. Set `phase: interview`, name the items in `STATE.md`'s `next` line, tell the human to run `/the-factory:spec <topic>`, and stop.
  - `TEST`: the failing check is a test a test-writer wrote, and it is the test that disagrees with the spec. It becomes a fix task for the test-writer.
  - `IMPL`: everything else. It becomes a fix task for an implementer.
  When you cannot tell, it is `IMPL`.
- With `TEST` or `IMPL` items and `fix-round` below `max-fix-rounds`: increment `fix-round`. Group the items into fix tasks by repository and by the files they name, so that one cause is fixed once. A fix task is a row in the Tasks table like any other, with a new ID and the files its items name as `owns`. The `LOG.md` line that adds it reads `fix task <id>: <one line saying what is wrong>`; the dashboard shows that line as the task's name. Return to step 3 for those tasks; their task gate runs with `--fix`. A fix brief is marked `Fix` and carries, per item, the AC text, the verifier's command, expected against actual, and the location, and nothing else from the verifier. For a ui-reviewer finding it carries the check, the page and width, the element, what was seen against what was expected, and the screenshot's path; for a `U10` finding also the mock file it was compared with. An AC that also failed in the previous round gets the next model tier up and the path of the previous fix's work file. After the fixes merge, go to step 5 for a full verification with a fresh verifier, and a fresh ui-reviewer if one ran. Do not simplify again.
- `fix-round` has reached the limit: stop fixing. Set `phase: report`; the failures go to the human as they are.
- `UNVERIFIED` items never trigger a fix round and never disappear. They go to the report.

## Done when

`check.py <H> <topic> verify` exits 0 (and `ui`, when a ui-reviewer ran, exits 0 or was given up on after two tries), a baseline was taken for every repository in the Repos table, every task is `done` or `retired`, every topic branch contains its task branches, no worktree remains under `wt/`, and `phase` is `report`.
