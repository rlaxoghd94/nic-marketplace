---
name: check-health
description: Check the health of a whole codebase - map the project, have agents review all of its code group by group, confirm each finding with a second agent, and report what to fix by severity. Remembers the results in HEALTH.md, so later checks review only what changed. Use /the-factory:check-health [path], autopilot [path] to run without any question, scan [path] for the signals without an agent, or ignore <id> <reason> [path] to drop an item. Needs no init, but remembers nothing without it.
argument-hint: "[autopilot | scan | ignore <id> <reason>] [path]"
disable-model-invocation: true
---

Arguments: `$ARGUMENTS`

Usage:

- `/the-factory:check-health [path]`: the full check. The first one reviews all of the code and asks before it spends money on that; later ones review what changed.
- `/the-factory:check-health autopilot [path]`: the same check without a single question, for when nobody is there to answer.
- `/the-factory:check-health scan [path]`: linter results, open items and what a check would have to read. No agent.
- `/the-factory:check-health ignore <id> <reason> [path]`: move an open item to the ignored list. The path is written with a `/` here, like `./api`.

`path` is a repository or worktree directory; without it the current directory is used. `autopilot`, `scan`, `ignore` and `help` as the first word are always modes; a folder with such a name is given as `./scan`. If the argument is `help`, or cannot be read as one of these, show the usage with one example and stop.

Read `${CLAUDE_PLUGIN_ROOT}/reference/standalone.md` first; it defines the language, the repository (`Work dir`) and panes. Its target, checks and brief do not apply: `health.py` picks what to read and writes the briefs.

## Commands

`health.py` below stands for `python3 "${CLAUDE_PLUGIN_ROOT}/scripts/health.py"`. Quote every path, and write paths out in full: shell variables do not last from one Bash call to the next.

Find the home `H`: the nearest folder from the repository root upwards with `.the-factory/PROJECT.md`, else the path in the marker `<git-common-dir>/info/the-factory-home`. In a linked worktree whose own root has that file, the marker comes first. A marker whose folder has no `.the-factory/PROJECT.md` counts as no marker.

`<options>` is the same in every call of one check:

- With a home: `--lang <en|ko>`. The results are in `H/.the-factory/`.
- Without a home: `--dir "<temporary folder>/.the-factory" --lang <en|ko>`, where the temporary folder is the output of `cd "$(mktemp -d)" && pwd -P`, run once. The results are in that `.the-factory` folder. Keep the name: the review agents may write only below a folder called that.

Exit 0 is success. On exit 1 the message is on stderr; show it and stop, except where a step says otherwise. Say in a sentence what it means for the person, and that running the same command again continues the check (with a home).

One message can come from every command: `<path>/lock: <reason>`. Another check-health command is running on the same repository at this moment, probably in another session, and this one changed nothing. Tell the person so and stop, also with `autopilot`: do not wait for it, do not try again in a loop, and never remove the lock file. A lock that a crashed command left behind does not get in the way, since the next command takes it over by itself. If agents of this check are done or running, leave their work files where they are, stop the agents, close the panes you opened, and say that the same `/the-factory:check-health` goes on from there once the other one has ended.

## Ignore

The word after `ignore` is the ID. The last word is the path when it names an existing directory and holds a `/` or is `.`; everything else is the reason. When it names an existing directory without either, run nothing yet: ask whether it is the path or part of the reason. When it starts with `./`, `../`, `/` or `~` but names no existing directory, run nothing and ask: it is probably a mistyped path, and the ID would be looked up in the current repository. Without a reason, record nothing and ask for one. Then run this, with the reason in the human's words and quoted for the shell, show its output, and stop. It needs a home:

```sh
health.py ignore "<Work dir>" <id> --reason '<reason>' --lang <en|ko>
```

## Scan only

Run this with a Bash timeout of 600000 ms, since a scan can start three linters of up to two minutes each. Leave `--dir` out, also without a home. Show the output as printed and stop. If it starts with `LEFTOVER`, say that the files listed there are from an earlier check that did not finish, and that the next full check asks what to do with them.

```sh
health.py scan "<Work dir>" --lang <en|ko>
```

## Check

With `autopilot`, ask the human nothing at any point. Steps 1, 3 and 4 say what to do instead; note each of these for the report.

### 1. Scan

Use a Bash timeout of 600000 ms:

```sh
health.py scan "<Work dir>" <options>
```

With `autopilot`, add `--move-leftover`. If the output then starts with `MOVED <folder>`, files of an earlier check were moved to that folder and nothing was deleted; note the folder for the report.

Otherwise, if the output starts with `LEFTOVER <n>`, the next `n` lines are files that an earlier check left behind. Show the paths and ask whether they may be deleted. On yes, delete exactly those files and go on; the scan does not have to run again. On no, stop.

### 2. Get the next tasks

```sh
health.py next "<Work dir>" <options>
```

It prints one line of JSON:

- `tasks`: at most 6, each with `id`, `kind`, `brief`, `work` and `prompt`. All of them can run at the same time.
- `done`: true when nothing is left. Go to step 6.
- `message`: only there when the repository has no files to review; `done` is then true. Tell the human this sentence as it is, and go to step 6 all the same.
- `plan`: what is still to be read. `first` is true until some code of this repository has been reviewed, `units` is how many groups of files are left, `reads` how many times an agent reads such a group, `runs` up to about how many agent runs the check takes in total, `cost_low` and `cost_high` the estimate in dollars: from the reads alone to all those runs.

If it exits 1, show the message and stop. Do not run `save`. Say where the files are, and what the message means:

- `<path>/lock: <reason>`: see Commands.
- `<path>:<line>: <reason>`: a line of `map.md` or `HEALTH.md`, which people may edit, cannot be read. Name the file and the line to repair. With a home, nothing that was reviewed is lost, and the same `/the-factory:check-health` continues the check after the repair. Without one, a new run starts over.
- Anything else: the check failed, because the project could not be mapped or for the reason that the message gives.

Say that no code was reviewed only when no task except the map was taken in this check. An earlier run counts too: the output of `scan` says when it goes on with a check that was cut off.

Do this at most once per run, right after its first `next`: if that returns tasks whose `work` file already exists, an earlier run was cut off after their agents finished. `take` those tasks as in step 5. One that is refused has no agent left to correct it: only `touch` its brief, so that the old file does not pass for a new result. Start no agent and ask nothing yet, and always go back to the start of step 2: the next `next` returns the tasks that are still open, with a `plan` that is up to date.

### 3. Ask about the cost, once

Only when `first` is true, `units` is more than 0 and this run has not asked yet. On a first check that is the second `next`: the first one only has the task that maps the project. Later checks never ask.

Before you start the agents of this `next`, tell the human in plain sentences, with the numbers filled in:

- This is the first check of this repository, so all of its code is reviewed. Later checks review only what changed.
- The code is split into `units` groups of files. That makes `reads` readings, since important groups are read twice, by different agents.
- With confirming what they find, checking the connections between groups, a third reading where the second one found something new, and updating the map, it can come to about `runs` agent runs in total. How many depends on what is found.
- The estimate is `cost_low` to `cost_high` dollars: the low end is the readings alone, the high end all of those runs. Both the number of runs and the cost are estimates, not limits.
- Without a home: the results go to a temporary folder, so the next check starts over and costs the same again; `/the-factory:init` changes that.

Then ask whether to go on. On no, stop and start no agent. With a home, say that the map of the project is kept and that the same command continues from here. Without one, say that the next check starts over.

With `autopilot`, do not ask. Note the five numbers for the report and go on.

### 4. Start the agents and wait

Start all `tasks` in one message, each as its own `the-factory:health-reviewer` with the Agent tool. The prompt is the task's `prompt`, character for character: the cost is found by it. Keep each agent's ID with its task `id`.

If the gate refuses the Agent tool, run each task in a pane as Panes in `standalone.md` describes, with these differences: the brief and the work file are the task's, the text for the agent is its `prompt`, and `usage.py open` is skipped. This also holds for a repository without a home, whatever `standalone.md` says about it. Keep each pane's ID and session ID with its task.

Then wait for all of them with one Bash command in the background, with `--work` and `--brief` once per task and in the same order:

```sh
python3 "${CLAUDE_PLUGIN_ROOT}/scripts/await_work.py" --role health-reviewer --timeout <seconds> --work "<work of task 1>" --brief "<brief of task 1>" --work "<work of task 2>" --brief "<brief of task 2>"
```

The timeout is `pane-timeout-minutes` from `PROJECT.md` times 60, or 1800 without it. End your turn's work on this command; do not poll. If every agent started with the Agent tool has returned before it ends, stop the command and go on: a work file that is missing or malformed keeps it waiting until the timeout.

- Exit 0: every work file is complete.
- Exit 1 or 2: the time is over. It prints one line per task, `<work file> <state>`; with a single task the line has only the state. `STATUS: DONE` and `STATUS: PARTIAL` are complete; a missing `STATUS:` line or an unknown status is a malformed file, which step 5 deals with. For an agent that is still working, wait once more with the same command. In a pane, look first, as `panes.md` says for a wait that timed out: if a permission question is open there, tell the human which pane it is and wait again; with `autopilot` do not wait for an answer. If an agent is still not finished after that, stop it (TaskStop for one started with the Agent tool, closing its pane for the other kind); its task has failed (step 5).

### 5. Take the results

One call for all tasks that have a work file. For a task that ran in a pane, write `<id>=<session uuid>` instead of `<id>`:

```sh
health.py take "<Work dir>" <id> <id> <options>
```

It prints `TOOK <n>`. Exit 1 means that some were refused, with one line for each on stderr; the others count and are not taken again.

- `<work file>: <reason>`: the file breaks its format. `touch` the task's brief first, so that the wait does not end on the old file. Send that line to the same agent (SendMessage to its ID, or to its pane) and ask it to correct its work file as its instructions say. Wait as in step 4 for that work file, then `take` that `id` again. Do this once per task. Never correct or write a work file yourself.
- `<id>: <reason>`: the script is not waiting for this task. Leave it; the next `next` says what is left.
- `<path>/lock: <reason>`, without a `TOOK` line: nothing was taken; see Commands.
- `<path>:<line>: <reason>`, without a `TOOK` line: `map.md` or `HEALTH.md` cannot be read. No agent is at fault and nothing was taken. Close the panes you opened, then tell the human what to repair and stop, as in step 2. The work files stay, and with a home the next run takes them.

A task has failed when its file is refused a second time, when its agent ended without a work file, or when its agent had to be stopped. Record each failed task with a call of its own, with `<id>=<session uuid>` for a pane, and go on. It prints `GAVE UP <id>`, and the report names what was not reviewed because of it:

```sh
health.py take "<Work dir>" --give-up <id> <options>
```

In a pane, close the task's pane right after its `take` succeeded or it was recorded as failed: the script has the result by then, so do not wait for `save` as `standalone.md` says. After a first refusal keep it open, since the correction is sent there. Close only panes you opened.

When every task of this round is taken or recorded as failed, go back to step 2.

### 6. Save

```sh
health.py save "<Work dir>" <options>
```

It updates `HEALTH.md` and prints the report. The last line, after an empty one, is `COUNTS <json>`. It is for you, for the report in step 7; do not show it.

On exit 1, when the message names tasks that are still to do, go back to step 2; when it begins with `<path>/lock: `, see Commands. Otherwise run the same command once more: it finishes what the first one began and never counts anything twice. If it fails again, show the message and where the files are, and stop. When the message names something the human has to repair, say that, with a home, the same `/the-factory:check-health` finishes the check after that; without one, a new run starts over.

### 7. Report

Write in the human's language, in plain sentences. Someone who has never seen this skill must understand it: say "a group of files", not "unit". Give, in this order:

1. One or two sentences on how much of the code was reviewed, from the first lines of the report, and whether anything was left out. The report itself lists what was not checked and why; point to that list instead of retelling it. If nothing had changed and no agent ran, say that this is the result of the last check.
2. The counts by severity, from the `COUNTS` line: new (`new`), still open (`still_open`) and closed (`resolved` and `gone` added up: the problem is solved, or its file is gone). Each has `P0`, `P1`, `P2` and `total`. P0 is to be fixed now, P1 this week, P2 when that code is touched anyway. If `not_checked` is more than 0, say that this many of the items still open could not be confirmed this time.
3. One sentence that the report calls such a group of files a unit (in Korean `묶음`). Then the report of `save`, as printed, without the `COUNTS` line. It has the ten most serious items with file and line, what was not checked and why, and the cost. Change nothing in it, and never turn "no confirmed findings" into "no problems".
4. Where the results are: the full path of `HEALTH.md`. With a home, add that `/the-factory:dashboard` shows the same items under Health. Without a home, say that this is a temporary folder which the system may delete. The report already ends by saying that the next check costs the same again; do not repeat it.
5. With `autopilot`, one line for each thing you noted: the folder that files of an earlier check were moved to; for a first check, the number of groups, reads and agent runs and the estimated cost next to the actual cost from the report; a pane that waited for a permission.

Do not fix, ignore, commit or push anything, and do not set up a schedule. The human picks the items and asks for the work separately.

Done when the human has the report, has said no to a question, or knows why the check failed and where its files are.
