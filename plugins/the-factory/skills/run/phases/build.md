# Phases: plan, build, simplify, verify

Goal of these phases: the spec implemented on one local topic branch per repository, reduced, and judged by an agent that did not build it.

`<repo>` below always means the repository's physical path from PROJECT.md. The topic branch is `<branch-prefix><topic>` in every repository.

## 1. Plan (`phase: plan`)

- **Scale S**: make one card yourself: `python3 "${CLAUDE_PLUGIN_ROOT}/scripts/ledger.py" task <H> <topic> T1 --repo <repo name> --reqs <all requirement IDs> --role implementer --model sonnet/high --owns "<paths>" --title "<what it makes>"`. `--owns` holds the files the explorer identified and the test paths that go with them (the task gate rejects a change outside `owns`). Its brief names, per AC, the entry point an acceptance test drives (a command, endpoint, page or public function, usually the one in the AC's `verify`) and what it observes there; the implementer writes those tests before the code.
- **Scale M or L**: dispatch the planner (at scale L with `model: fable` and `effort: high`; at M its own default). Then make its cards: `python3 "${CLAUDE_PLUGIN_ROOT}/scripts/ledger.py" plan <H> <topic> --from <planner's work file>`. It reads the Tasks table of that file; you change nothing in it. An exit 1 is a defect of the plan: treat its line like a line of the plan gate below.
- `SPEC-GAP` from the planner: run `python3 "${CLAUDE_PLUGIN_ROOT}/scripts/ledger.py" phase <H> <topic> interview --reason "SPEC-GAP"` and `python3 "${CLAUDE_PLUGIN_ROOT}/scripts/ledger.py" set <H> <topic> next "<the gaps>"`, tell the human to run `/the-factory:spec <topic>` to settle them, and stop.
- **Re-plan** (after feedback, a spec change or a merge conflict): give a new planner card the current table and the cause, then run the same `plan --from` on its work file. Merged tasks keep their IDs and stay `done`; a task named in the `replaces` column becomes `retired`. A task the new plan drops without a replacement: `python3 "${CLAUDE_PLUGIN_ROOT}/scripts/ledger.py" retire <H> <topic> <card> --reason "<why>"`. A `problem` or `failed` task the new plan keeps unchanged runs again after `python3 "${CLAUDE_PLUGIN_ROOT}/scripts/ledger.py" retry <H> <topic> <card> --reason "<what the re-plan settled>"`.

Then, at every scale and after every re-plan, run the gate:

```sh
python3 "${CLAUDE_PLUGIN_ROOT}/scripts/check.py" <H> <topic> plan
```

It exits 0 when every AC of the spec is covered by a task that is not retired, every task names one registered repository and the files it owns, `after` points at tasks that exist, no two `parallel: yes` tasks of one repository may own the same file, and an implementer that shares an AC with a test-writer of its repository comes after it and owns none of its test paths: acceptance tests are written first. Each printed line names one defect. Send the lines to the planner once, as a new planner card (at scale S, make a corrected card with the next ID and retire yours: `python3 "${CLAUDE_PLUGIN_ROOT}/scripts/ledger.py" retire <H> <topic> T1 --by T2 --reason "<the line>"`); if the gate still fails, stop and put them to the human. You do not start a task on a plan that fails it.

Record the planner's `risk-review` answer: `python3 "${CLAUDE_PLUGIN_ROOT}/scripts/ledger.py" note <H> <topic> --kind risk-review --text "<yes or no, and its reason>"`.

## 2. Branches

For each repository that has a task and no row in the Repos table yet: its working tree must be clean (if not, stop and ask the human). Then `git -C <repo> switch -c <topic branch>` from its current HEAD, and record it: `python3 "${CLAUDE_PLUGIN_ROOT}/scripts/ledger.py" repo <H> <topic> <repo name> --branch <topic branch> --base <the commit it was cut from>`. `base` never changes afterwards.

**Baseline.** Before any task runs in that repository, run its profile `lint`, `test` and `build` commands once at `base`, each with its output sent to a file under `work/` so that it stays out of your context; you need only the exit codes. If all pass, there is no baseline file. If any fails, write `<topic>/baseline-<repo>.md`: one line per failing command, and under it the names of the failing tests or the last 20 lines of output. Tell the human in one line that the repository was already failing there, and go on. The baseline is written once and never updated.

**Screen baseline.** If the repository has a row in PROJECT.md's UI table with a `serve` command and a `url`, also record what its screens already get wrong, so that the ui-reviewer can tell old findings from new ones:

```sh
node "${CLAUDE_PLUGIN_ROOT}/scripts/ui_probe.cjs" --cwd <repo> --serve "<serve>" --url <url> --pages <pages> --widths <widths> --out H/.the-factory/<topic>/ui-baseline-<repo> --no-shots
```

It starts the app, measures, and stops it. Exit 0 leaves `ui-baseline-<repo>/probe.json`; you do not read it. Exit 3 (no Playwright or browser) or 4 (the app did not come up): run `python3 "${CLAUDE_PLUGIN_ROOT}/scripts/ledger.py" note <H> <topic> --kind ui-probe --text "<the printed line>"` and go on without a screen baseline. Like the other baseline, it is taken once.

Run `python3 "${CLAUDE_PLUGIN_ROOT}/scripts/ledger.py" phase <H> <topic> build`.

## 3. Build in waves

Repeat until every task is `done`, which means merged, or `retired`:

1. A wave is every `ready` card of the Tasks table. A card is `waiting` until its `after` tasks are `done`; the script moves it to `ready`. `after` may point at a task in another repository.
2. For each task in the wave decide where it works:
   - It is the only task of the wave in its repository: it works in `<repo>` itself, on the topic branch.
   - Otherwise: `git -C <repo> worktree add H/.the-factory/<topic>/wt/<id> -b <topic branch>--<id> <topic branch>`, and it works there.
3. Dispatch the wave in one message, as `reference/dispatch.md` describes.
4. Handle each return (`dispatch.md`, Returns). A task is merged only when its `gate` there exits 0, and only `merge` in step 5 makes it `done`.
5. For each task that used a worktree and passed its gate, in task-ID order: `git -C <repo> merge --no-ff <topic branch>--<id>`, then `python3 "${CLAUDE_PLUGIN_ROOT}/scripts/ledger.py" merge <H> <topic> <card> --commit <the merge commit>`, then `git -C <repo> worktree remove H/.the-factory/<topic>/wt/<id>` and `git -C <repo> branch -d <topic branch>--<id>`. A task that worked on the topic branch directly needs no git merge: run the same `ledger.py merge` with its last commit as soon as its gate passes.
6. A merge conflict means the plan gave two tasks the same ground. Run `git -C <repo> merge --abort` and send the conflict to the planner. Do not resolve it yourself.

### Integration check

When the last task is merged, run each changed repository's profile `test` and `build` commands once on the topic branch, output to a file under `work/` as for the baseline. A failure that is not in that repository's baseline goes back to step 3 as a fix task (step 6 says how a fix task is written) without touching `fix-round` and without dispatching the verifier: a verifier is not spent on a tree that does not build. Do this at most twice per attempt; if it still fails, go on and let the verifier record it.

## 4. Simplify (`phase: simplify`)

Skip this step if the `simplify` slot is `off`. Otherwise run `python3 "${CLAUDE_PLUGIN_ROOT}/scripts/ledger.py" phase <H> <topic> simplify` first. Then dispatch one simplifier per repository in the Repos table, in one message, each with its own card (`card --role simplifier --repo <repo name>`) and on that repository's `base..HEAD` with the resolved skill name or `none`. Their `Suspected bugs` are not fixed here; carry them into the report.

## 5. Verify (`phase: verify`)

Run `python3 "${CLAUDE_PLUGIN_ROOT}/scripts/ledger.py" phase <H> <topic> verify` first. Note each repository's current HEAD. In one message, dispatch:

- one verifier, always, with every repository's range;
- one risk-reviewer, if the planner said `risk-review: yes`, or `git -C <repo> diff --name-only <base>..HEAD` in any repository shows auth, secrets, input handling, schema or migration, deployment or network configuration, or dependency manifests.

- one ui-reviewer, if `git -C <repo> diff --name-only <base>..HEAD -- <ui-paths>` prints a file for any repository with a row in PROJECT.md's UI table. Write each glob of `ui-paths` as its own `':(glob)<pattern>'` pathspec. It gets only the repositories whose UI paths changed.

Give them only what `dispatch.md` allows. Each verification uses a new verifier and a new ui-reviewer, each with a new card; never continue an earlier one.

## 6. Act on the verdict

Before anything else, record the verifier's return (`dispatch.md`, Returns). `ledger.py return` runs the `verify` gate of `check.py` on its work file, and its last line is `<card> done` when the gate passed and `<card> problem` when it did not. To see every reason a gate failed, run it yourself:

```sh
python3 "${CLAUDE_PLUGIN_ROOT}/scripts/check.py" <H> <topic> verify
```

It prints `ok` and exits 0 when the verifier's file is finished, gives every AC of the spec exactly one verdict, carries a `STATUS` that agrees with its rows, and judged the current tip of each repository's topic branch (the branch in `STATE.md`'s Repos table, wherever it is checked out). Any other exit means the verifier's result is not usable, whatever its `STATUS` says; each printed line names one reason. Then run `python3 "${CLAUDE_PLUGIN_ROOT}/scripts/ledger.py" retry <H> <topic> <card> --reason "<the first printed line>"` and start the same card again with a fresh verifier and the same inputs. If its second run ends in `problem` too, stop and put the printed lines to the human. This spends no fix round, and you never edit the verifier's file to make the gate pass.

When the verifier's card is `done`, attach its verdicts to the tasks, before `fix-round` or `attempt` changes:

```sh
python3 "${CLAUDE_PLUGIN_ROOT}/scripts/ledger.py" verify <H> <topic> --work <verifier's work file>
```

A verifier that says `FAIL` is `done` too when its file passes the gate; the failures go to the tasks.

If a ui-reviewer was dispatched, its `return` runs its gate in the same way:

```sh
python3 "${CLAUDE_PLUGIN_ROOT}/scripts/check.py" <H> <topic> ui
```

It exits 0 when the ui-reviewer's file is finished, gives each of its ten checks one verdict, has a finding behind every `FAIL`, compared the screens with the approved mock when the spec names one, and judged the current tip of the branches it names. When its card is `problem`, `retry` it and start the same card once more with a fresh ui-reviewer; a second failure goes into the report as "screen review not usable" with the printed lines, and the verifier's verdict stands on its own.

With the gates passing:

- Verifier `PASS`, no `HIGH` risk finding and no ui-reviewer `FAIL`: run `python3 "${CLAUDE_PLUGIN_ROOT}/scripts/ledger.py" phase <H> <topic> report` and read `report.md`.
- Any `FAIL`, scope creep, `HIGH` risk finding, or ui-reviewer finding: first label each item, and record each label: `python3 "${CLAUDE_PLUGIN_ROOT}/scripts/ledger.py" note <H> <topic> --kind label --text "<SPEC|TEST|IMPL> <AC or finding>: <one line>"`. A ui-reviewer finding is one `F<n>` entry of its `Findings`; its `Pre-existing` and `Looks` lines are never items.
  - `SPEC`: the spec's verify method cannot run or contradicts another requirement, or the item can only be settled by a decision the spec does not contain. No fix round is spent. Run `python3 "${CLAUDE_PLUGIN_ROOT}/scripts/ledger.py" phase <H> <topic> interview --reason "SPEC items"` and `python3 "${CLAUDE_PLUGIN_ROOT}/scripts/ledger.py" set <H> <topic> next "<the items>"`, tell the human to run `/the-factory:spec <topic>`, and stop.
  - `TEST`: the failing check is a test a test-writer wrote, and it is the test that disagrees with the spec. It becomes a fix task for the test-writer.
  - `IMPL`: everything else. It becomes a fix task for an implementer.
  When you cannot tell, it is `IMPL`.
- With `TEST` or `IMPL` items and `fix-round` below `max-fix-rounds`: run `python3 "${CLAUDE_PLUGIN_ROOT}/scripts/ledger.py" set <H> <topic> fix-round <the next number>`. Group the items into fix tasks by repository and by the files they name, so that one cause is fixed once. A fix task is an implementation card like any other, with a new ID and the files its items name as `owns`: `python3 "${CLAUDE_PLUGIN_ROOT}/scripts/ledger.py" task <H> <topic> <id> --repo <repo name> --reqs <the items' AC or requirement IDs> --role <implementer|test-writer> --model <model/effort> --owns "<paths>" --title "<one line saying what is wrong>" --origin <the cards whose work failed>`. The dashboard shows the title as the task's name. Add `--after <ids>` and `--parallel yes` by the plan's rules. Then run `python3 "${CLAUDE_PLUGIN_ROOT}/scripts/ledger.py" phase <H> <topic> build --reason "fix round <n>"` and return to step 3 for those tasks; their task gate runs with `--fix`. A fix brief is marked `Fix` and carries, per item, the AC text, the verifier's command, expected against actual, and the location, and nothing else from the verifier. For a ui-reviewer finding it carries the check, the page and width, the element, what was seen against what was expected, and the screenshot's path; for a `U10` finding also the mock file it was compared with. An AC that also failed in the previous round gets the next model tier up and the path of the previous fix's work file. After the fixes merge, go to step 5 for a full verification with a fresh verifier, and a fresh ui-reviewer if one ran. Do not simplify again.
- `fix-round` has reached the limit: stop fixing. Run `python3 "${CLAUDE_PLUGIN_ROOT}/scripts/ledger.py" phase <H> <topic> report --reason "fix rounds used up"`; the failures go to the human as they are.
- `UNVERIFIED` items never trigger a fix round and never disappear. They go to the report.

## Done when

`check.py <H> <topic> verify` exits 0 (and `ui`, when a ui-reviewer ran, exits 0 or was given up on after two tries), a baseline was taken for every repository in the Repos table, every task is `done` or `retired`, every topic branch contains its task branches, no worktree remains under `wt/`, and `phase` is `report`.
