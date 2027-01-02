---
name: health-check
description: Check the health of a whole repository - reviewers read all of its code bundle by bundle, a second one tries to refute each finding, and the result is reported by severity. Later checks review only what changed. Needs a factory home. Use /the-factory:health-check [autopilot] [path], or ignore <HK-ID> "reason" and restore <HK-ID>.
argument-hint: "[autopilot | ignore <HK-ID> \"reason\" | restore <HK-ID>] [path]"
disable-model-invocation: true
---

Arguments: `$ARGUMENTS`

Usage:

- `/the-factory:health-check [path]`: the check. A stopped check goes on with the same command.
- `/the-factory:health-check autopilot [path]`: the same check without a single question.
- `/the-factory:health-check ignore <HK-ID> "reason" [path]`: stop reporting a finding.
- `/the-factory:health-check restore <HK-ID> [path]`: report it again.

`path` is a directory; without it the current directory is used. The first word `autopilot`, `ignore`, `restore` or `help` is always a mode; a folder with such a name is given as `./ignore`. If the argument is `help` or cannot be read as one of these, show the usage with one example and stop. `ignore` without a reason: ask for one and record nothing.

Read Language and Repository in `${CLAUDE_PLUGIN_ROOT}/reference/standalone.md` first. Its target, checks, brief and relaying do not apply, and a directory that is not a repository is passed on to `HK`, which lists the repositories that have records.

The script decides what is read and validates every result; the reviewers judge the code. You pass values on. Do not review code yourself, write no record, and never fix, commit or push what was found.

## HK

`HK` below stands for:

```sh
sh "${CLAUDE_PLUGIN_ROOT}/scripts/hk" --repo "<absolute path of the directory>"
```

Get the path once with `cd <dir> && pwd -P` and write it out in every call, quoted. Every command prints one JSON object. Exit 2 is a refusal: show the message (and what was printed on stdout) and stop, except where a step says otherwise. Where a message names another command to run a check, say `/the-factory:health-check` instead.

## Ignore and restore

Run `HK ignore <HK-ID> '<reason>'` (the reason in the human's words, quoted for the shell) or `HK restore <HK-ID>`. Say what changed (`id`, `ignored`) and give `counts` and `path`. Stop.

## Check

### 1. Plan

```sh
HK plan
```

Then go by `status`:

- `complete`: nothing has to run. Give the result as in step 5, saying that it is the last check's when `unchanged` is true. Stop.
- `planned`: go on with step 2.
- `running`: a check was stopped halfway. Skip steps 2 and 3 and go on with step 4.

`records` is `H/.the-factory/health/<repo>`; `H` is the factory home.

### 2. Consent

When `status` is `planned` and `first` is true, tell the human before anything starts: the number of `bundles`, `files` and `links`; the cost range `estimate.usd_estimate` in dollars with `estimate.assumption` (in the human's language, keeping the model ID and that it is an estimate and not a bill); and how many reviewers run at once, the smaller of `reviews` and 9. Then ask whether to go on, and on no, stop. With `autopilot` this consent is skipped: do not ask about the cost, state the same numbers and go on.

Before that question, also show these two when they apply:

- `old_records` is not empty: starting the check deletes these old records. Name every path.
- `untracked.count` is above 0: that many files git does not track are under review, so they are sent to the model. Name `untracked.names`; it holds at most 10 of them.

On no, nothing is deleted. With `autopilot`, say the same and do not ask.

Later checks do not ask. When `old_records` is not empty or `untracked.count` is above 0, say so in one line before `start`, and go on.

### 3. Start

```sh
HK start <run>
```

`<run>` is `run` from `plan`. It runs the repository's lint and test commands on a copy, so give the Bash call a timeout of 600000 ms. If `removed` in its output is not empty, say in one line that these old records were deleted.

### 4. Review until nothing is left

```sh
HK next --slots 9
```

Always 9; the script decides how many to hand out. `status` `complete` means the check is over: go to step 5. Otherwise:

1. **Earlier assignments** (`active`). An entry with `submitted` true: `HK accept <task> <agent>`. One without an `agent`: treat it as a new task. One that a reviewer of yours, or a pane still open under the name `agent`, is working on: wait for it with the others. Any other was left by a stopped session: `HK release <task>`.
2. **Bind** each task of `tasks` before its reviewer starts. The agent ID is the task ID with a sequence number, `<task>-1`, `<task>-2`, ..., a new number for every reviewer you start:

   ```sh
   HK bind <task> <agent ID>
   ```

3. **Start** one `the-factory:health-reviewer` per task, all in one message, as Starting reviewers says. The prompt is:

   ```
   Task: <task>
   show: sh "${CLAUDE_PLUGIN_ROOT}/scripts/hk" --repo "<absolute path>" show <task>
   submit: sh "${CLAUDE_PLUGIN_ROOT}/scripts/hk" --repo "<absolute path>" submit <task>
   ```

4. **Wait** for all tasks that are out, with one Bash command in the background, and end your turn's work on it:

   ```sh
   HK wait <task> <task> ...
   ```

   Give it no time limit argument: its own default is shorter than an assignment lasts. It prints `submitted` and `pending`; exit 1 means the time ran out. Do not poll. If every reviewer started with the Agent tool has returned before it ends, stop the command: what is not submitted will not come.
5. **Take the results.** For each submitted task, `HK accept <task> <agent ID>`. For each unfinished one whose reviewer has ended or is stuck, stop the reviewer first and then `HK release <task>`. When release answers `abandoned` true, that task is given up: keep its bundle's area for step 5. A task that was released comes back once under a new ID.
6. Go back to `HK next --slots 9`.

When a call refuses:

- `accept` or `next` says that files changed: run step 1 again and go on from its `status`.
- `accept` refuses a submission for another reason: `HK release <task> --discard`.
- `next` returns no tasks and nothing is `active` while `pending` is above 0: memory is short. Wait a minute (`sleep 60`) and call it again; after five times, say that the same `/the-factory:health-check` goes on later, and stop.

### 5. Report

In plain sentences, in the human's language, from the JSON of the finished check:

- the counts by severity from `counts` (`critical`, `high`, `medium`, `low`);
- what was checked: `coverage`;
- what is not confirmed: `unverified` (findings that could not be judged), each line of `limitations`, each entry of `checks` that did not pass, and the areas that were given up;
- the absolute path of `report.html`: `path`.

Never turn no findings into no problems. For other forms of the same result, name `/the-factory:health-report`. Fix nothing and commit nothing.

## Starting reviewers

Use rex panes when the session runs inside a working rex (`REX_BLOCK` is set and `rex whoami` succeeds) and `panes` in `H/.the-factory/PROJECT.md` is not `off`. Otherwise use the Agent tool.

With panes, take the rex syntax, layout and closing from `${CLAUDE_PLUGIN_ROOT}/skills/run/reference/panes.md`. Nothing else of it applies: there is no brief file, work file, `STATE.md`, `usage.py` or `await_work.py`. The pane's working folder is the factory home, and its name is the agent ID:

```sh
rex split -b <anchor> --split=<right|below> -c "<H>" --label <agent ID> --focus=false --json -- claude --agent the-factory:health-reviewer '<prompt>'
```

Keep the pane ID (`.block_ids[0]`) only to close the pane, with `rex block close <pane-id>`, once its task is accepted or before it is released. When the wait ran out and a pane shows a permission question, do not answer it: tell the human which pane waits, renew the assignment with the same `HK bind`, and wait again. With `autopilot` do not wait for an answer: close the pane and release the task.

Done when the human has the result, has said no to the cost, or knows why the check stopped.
