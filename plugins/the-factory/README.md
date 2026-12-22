# the-factory

A Claude Code plugin that takes a request from spec to a verified change, and stops for a human decision before anything is pushed.

한국어 문서: [README.ko.md](README.ko.md)

## Pipeline

| # | Step | Who |
| --- | --- | --- |
| 1 | Draft a spec with testable acceptance criteria | spec author (`/the-factory:spec`), explorer |
| 2 | Attack the spec, then interview the human | spec-critic, spec author |
| 3 | Split the work and assign agents, models and effort | planner |
| 4 | Build: acceptance tests for each AC first, then the code that passes them, in parallel worktrees where the plan allows | test-writer, implementer |
| 5 | Reduce the merged change, then verify it against the spec | simplifier, verifier, risk-reviewer |
| 6 | Report with evidence and ask for approval | orchestrator |
| 7 | Classify feedback as a spec change or an implementation defect | orchestrator |
| 8 | Repeat 3 to 7 until approved or a limit is reached | |
| 9 | Commit, push and open a PR, on the human's command | `/the-factory:ship` |

The spec author and the orchestrator are main sessions, and they may be different sessions: the spec can be written in one terminal on the strongest model and built in another, because all state is on disk. Neither writes product code, and only they talk to you. The orchestrator never edits the spec; feedback that changes requirements goes back to `/the-factory:spec`.

### Acceptance tests first

Building follows acceptance test-driven development (ATDD). Before any production code is written, each acceptance criterion becomes a test that drives the change from outside, through the entry point the planner names for it (a command, an endpoint, a page or a public function), and fails because the behaviour is missing. The code is then written until those tests pass, so a task's finish line is executable from its first minute and a misread spec turns red during the build rather than at verification.

- When the plan has a test-writer for an AC, it writes those tests from the spec alone, and the implementer of that AC starts after it, with the tests as its target and no right to edit them. The plan gate refuses a plan where the two run together or the wrong way round.
- Otherwise the implementer writes the acceptance tests itself, sees them fail, commits them, and only then builds.
- Unit tests of internal functions come after the code, and only where the acceptance tests cannot cover the cases one by one: boundaries, parsing, calculations. Testing behaviour first leaves the internal structure free to change, which is also what the simplifier relies on.
- The verifier still judges every AC on its own, without the builders' account.

### The flow when nothing goes wrong

One topic from request to pull request, with no failed check and no feedback round. Circles are agents or the main session, hexagons with a tick are checks run by code (`scripts/check.py`, `hooks/gate.py`), and orange squares are you. The build runs in waves, and each box is one task. In wave 1, T1 (a test-writer) writes the acceptance tests for R1 while T3 (an implementer with no test-writer) builds R2 from its own acceptance tests to its detail tests. Both are merged at the end of the wave; only then does T2 build R1 against T1's tests. Detail tests are part of the implementer's task and are merged with its code. A plan may have more tasks and waves, or only one. When a check fails or you reject a report, the flow goes back as steps 7 and 8 above describe.

<img src="docs/flow.en.svg" alt="the-factory flow from request to pull request: spec, run and ship, with agent steps, code gates and human decisions on a left-to-right graph" width="100%">

## Commands

Every command is started by a human only; the model cannot invoke them on its own. Each shows its arguments as you type it, and answers `help` or a missing argument with its usage instead of guessing. `/the-factory:help` lists them all and shows where each topic stands.

| Command | What it does |
| --- | --- |
| `/the-factory:setup` | Once per machine: check the required and recommended tools and skills, and print install commands |
| `/the-factory:init [single\|workspace] [path]` | Once per home: choose English or Korean, detect each repository's commands, register them with the gate, resolve integrations |
| `/the-factory:spec <topic> [request]` | Write or revise the spec in conversation with you. Runs on the session's own model and effort |
| `/the-factory:run <topic>` | Plan, build and verify from the confirmed spec, or resume from the recorded state |
| `/the-factory:ship <topic> [pr]` | After approval: commit and push each changed repository, and optionally open a PR per repository |

### Agents on their own

Four of the agents are also useful outside the pipeline. These commands need no `init`, keep no state, and report in the conversation.

| Command | What it does |
| --- | --- |
| `/the-factory:simplify [path] [uncommitted\|staged\|branch\|a..b]` | Reduce a change without altering behaviour |
| `/the-factory:verify <spec path \| topic> [path] [target]` | Check a change against a spec, criterion by criterion |
| `/the-factory:risk [path] [uncommitted\|staged\|branch\|a..b]` | Review a diff for security, data and deployment risk |
| `/the-factory:critique <document path \| topic> [path]` | Find gaps and unverifiable criteria in a spec |

`path` is a repository or worktree directory; without it they use the one you are in. With no target they look at your uncommitted changes if there are any, otherwise at the current branch against the default branch. Nothing has to be staged or committed: new, untracked files count as part of your uncommitted changes. Only `simplify` leaves untracked files out until you `git add` them, because it cannot snapshot them.

On uncommitted or staged work, `simplify` first records a snapshot with `git stash create` and tells you the hash; it then edits the working tree without committing or staging, so `git diff` shows exactly what it did and `git restore --source=<hash> --worktree -- .` undoes it. A result from these commands is not a factory approval.

### Memory

The librarian keeps a wiki in the home, so a topic starts from what earlier topics settled instead of from nothing. `spec` asks it what is already known before drafting, and `ship` has it file what the topic taught. Both are skipped with `memory: off` in `PROJECT.md`.

| Command | What it does |
| --- | --- |
| `/the-factory:librarian <question>` | Ask what the wiki knows; the answer names the pages it came from |
| `/the-factory:librarian ingest <topic \| file>` | File a topic or a document by hand, for work that did not go through `ship` |
| `/the-factory:librarian note <text>` | File something you state as a decision |

The wiki has three kinds of page: `decisions/` (what a human stated), `map/` (where things live, stamped with the commit they were true at), and `gotchas/` (what went wrong and how it is really checked). Code facts from the wiki are treated as leads for the explorer to confirm. The verifier and the test-writer are never shown the wiki.

Where the wiki lives is the `wiki:` line of `PROJECT.md`: `.the-factory/wiki` by default, or an absolute path such as an existing Obsidian vault. The folder is plain Markdown with wikilinks and opens in Obsidian as it is.

### Dashboard

| Command | What it does |
| --- | --- |
| `/the-factory:dashboard [stop] [port]` | Open a live dashboard in the browser, or stop it |

A topic's page answers, in this order: is anything waiting on you and what to do about it (the command to type, or the report to read), what the topic makes (the spec's goal and non-goals), where it is in spec → plan → build → verify → report → ship and how many tasks are done, what is being done right now in plain words, what is left as steps (tasks of one step run side by side, a later step waits for an earlier one), what happened so far as events, and how the newest report turned out (pass, fail and not-verified counts, risks by severity, where to look first). The topic list shows for each topic whether it waits on you, its goal in one line and its progress. Task IDs, agents, models, effort, branches, panes and the raw log are folded at the end of the page, and each attempt's report opens as its own page. All of it is read from files the run already writes (`spec.md`, `STATE.md`, `LOG.md`, the planner's work file, each task's work file, `attempts/`); nothing is summarised by a model, and a field a file does not have is left empty. It updates on its own as the files change. It reads `.the-factory/` and `rex` and nothing else: no hook, and it writes no factory file. Approve and Reject on a report only copy the reply and focus the orchestrator's pane, because a decision still has to be typed there by you. It is `skills/dashboard/server.py`, Python standard library only, on 127.0.0.1. While the verifier runs it shows how many criteria are judged so far. A report waiting for your decision is run through the same `report` gate the orchestrator uses, and the page says so when it no longer matches the verifier's result or the current code. A pane whose screen has not changed for ten minutes, and a topic in a working phase with no recorded progress for `pane-timeout-minutes`, appear under "Waiting on you", as do a blocked task, an open spec interview and an approved topic that is not shipped yet.

#### Time and cost

Every agent run is recorded in `<topic>/usage.jsonl`: which task and role, how long it ran, its tokens (input, cache write, cache read, output) and its cost. `scripts/usage.py` reads them from Claude Code's own session transcripts after each return, so nothing is asked of the agent. A pane agent is started with a session id the orchestrator chose (`claude --session-id`); an in-process agent is found among the session's subagents by its role and the work file its brief names. The orchestrator's own session is counted too, from one phase change to the next, so the topic total includes spec, planning, merging and the report.

Cost is an estimate at the list prices in `usage.py` (with the date they were checked), counted once per reply. For a pane session that has ended, Claude Code's own total is used instead: it also counts side calls such as titles and web page summaries, which leave no usage in the transcript and make the estimate run 0 to 5 percent low. Either way it is not a bill; on a subscription it is what the same tokens would cost on the API. A Claude model that `usage.py` does not list yet is looked up on the public [pricing page](https://platform.claude.com/docs/en/about-claude/pricing) when its run is recorded; the request carries nothing about you or the run, and the prices are cached in `~/.cache/the-factory/prices.json`. If the lookup fails, or the model still has no known price, it adds its tokens and no cost, and the page says so.

The dashboard shows the topic's estimated cost, agent time, the time from the first run to the last, tokens, a breakdown by role and model, and the time and cost of each task (a retried task adds its runs up). Agent time adds up runs that ran side by side, so it is longer than the wall clock when tasks run in parallel; the page shows both. The report gets the same totals in its `Time and cost` section, and the topic list shows each topic's total. `usage.jsonl` survives `/the-factory:ship`.

The planner, implementer, test-writer and explorer have no command of their own: without a plan, a task and owned files they do nothing the main session would not do.

## Single repository or workspace

`init` decides by where you run it. Pass `single` or `workspace` to choose explicitly, for example when the workspace folder is a git repository itself.

| You run `init` in | Mode | The factory covers |
| --- | --- | --- |
| a git repository | `single` | that repository |
| a plain folder whose children are git repositories (symlinks are fine) | `workspace` | every child repository you keep in `PROJECT.md` |

A workspace topic has one spec, one task table and one approval across its repositories. Each task belongs to one repository; each changed repository gets its own topic branch, its own commit and its own pull request. You can start a session in the workspace folder or inside any registered repository, and the commands find the same home.

The plugin is written for the Claude Code CLI. All state is in files, so you can stop in one terminal or app and continue in another with `/the-factory:run <topic>`.

## Agents

| Agent | Purpose | Writes | Model / effort |
| --- | --- | --- | --- |
| explorer | Repository facts with evidence | work file | haiku / low |
| librarian | Recall from and file into the wiki | work file, wiki | haiku / low |
| spec-critic | Gaps and unverifiable criteria in the spec, including documentation a requirement leaves stale | work file | fable / high |
| planner | Tasks, file ownership, agent and model assignment | work file | opus / medium; fable / high at scale L |
| implementer | One task in one repository, inside the files it owns: acceptance tests first when no test-writer wrote them, the code, then detail tests | owned files | sonnet / high |
| test-writer | Acceptance tests from the spec, before the code exists | owned test paths | sonnet / medium |
| simplifier | Smaller diff, same behaviour | topic diff | sonnet / medium |
| verifier | Verdict per acceptance criterion, by execution; up to five labelled review notes from reading, which change no verdict | work file | opus / high |
| risk-reviewer | Security, data, deployment and dependency risk | work file | opus / high |

None of them can spawn other agents, talk to the human, or reach the remote.

## What is enforced, and by what

| Rule | Mechanism |
| --- | --- |
| `git push` and state-changing `gh` commands need a human confirmation | `hooks/gate.py` returns `ask` in the main session |
| Subagents never reach the remote | the same hook returns `deny` for any subagent |
| No silent push in `bypassPermissions` mode | the hook returns `deny` there, because a prompt is not guaranteed |
| Read-only agents write nothing but their work file | the hook denies their other `Edit`/`Write` calls |
| Subagents cannot alter the spec, state or reports | the hook denies writes in `.the-factory/` outside `work/` |
| Inside rex, agents start in panes | when the session runs inside rex and `panes` is not `off`, the hook denies the Agent tool for the-factory agents; outside rex it stays out of the way |
| Only the librarian writes the wiki, and it writes nothing else | the hook allows its writes under the `wiki:` folder and denies the rest |
| Only the approved content ships | the hook denies a push or pull request from a topic branch unless the topic is `approved` and the branch's tree hash is the one recorded at approval; `ship` checks the same before it starts. In a workspace the hook finds the repository from `git -C <repo>` or a leading `cd <repo>`; when it cannot tell which repository a push or pull request runs in, it denies |
| Task branches are never pushed, topic branches never force-pushed | the hook returns `deny` |
| The plan covers the spec before anything is built | `scripts/check.py <home> <topic> plan` must exit 0 after planning and every re-plan: every AC is covered by a task, every task names one registered repository and the files it owns, no two parallel tasks of a repository may own the same file, and an implementer that shares an AC with a test-writer comes after it and owns none of its tests |
| A task changes only the files it owns | `scripts/check.py <home> <topic> task <id> --since <commit>` must exit 0 before a task counts as done and is merged: the work file says `DONE`, there is a commit, nothing owned is left uncommitted, and every changed file matches the task's `owns`. A fix task must also name its root cause |
| A verdict is acted on only when it is complete and current | `scripts/check.py <home> <topic> verify` must exit 0 before the orchestrator acts on a verifier's result: every AC of the spec has exactly one verdict, every `PASS` and `FAIL` carries evidence, `STATUS` agrees with the rows, and each repository's judged head is the current tip of its topic branch, read by name so a branch checked out in another worktree needs no extra registration |
| The report says what the verifier said, about the code as it is | `scripts/check.py <home> <topic> report` must exit 0 after the report is written and again before an approval is recorded: the AC table equals the verifier's, and `head` and `tree` are current |
| In a pane, an agent is finished only when its work file says so | `scripts/await_work.py` waits for a work file newer than the brief with a `STATUS` that ends that role's work; a file that merely exists, says `RUNNING`, or is left from an earlier round does not count |
| Test independence, no behaviour change in simplification | agent instructions only |

The gate is active under a factory home and inside every repository `init` registered, including when you reach one by its real path instead of the workspace symlink. It matches command text, so it is a guard against mistakes and not a sandbox: a subagent with `Bash` could still write files through shell redirection or reach the remote through a script. Protect the default branch on the remote as the second layer.

## Files in the home

```
.the-factory/
  PROJECT.md            language, mode, repositories and their commands, integrations, wiki location, limits
  wiki/                 the librarian's pages: index.md, log.md, decisions/, map/, gotchas/
  <topic>/
    spec.md             requirements and acceptance criteria
    STATE.md            phase, attempt, repositories touched, task table, next action
    LOG.md              append-only event log
    attempts/<N>.md     report for attempt N and your decision
    usage.jsonl         time, tokens and estimated cost of every agent run and orchestrator window
    work/               agent outputs for the current attempt; emptied when it closes
    wt/<task>/          git worktree of a task running in parallel; removed after its merge
```

In single mode `init` keeps this folder out of git through `.git/info/exclude` unless you choose to track it. In every registered repository it also writes `.git/info/the-factory-home`, which is how the gate and the commands find the home. After shipping, a topic keeps only `spec.md`, its final report, `usage.jsonl` and a short `STATE.md`.

## Integrations

`/the-factory:setup` checks all of these and prints the install command for what is missing. mattpocock-skills is required; the others are recommended, and their step falls back without them. Change or disable a slot in the Integrations table of `PROJECT.md`.

| Slot | Default skill | Used in | Fallback |
| --- | --- | --- | --- |
| interview | `grilling` (mattpocock-skills) | spec interview | numbered questions with recommended answers |
| pr-body | `pr` (mattpocock-skills) | pull request description | repository PR template or a fixed outline |
| simplify | `ponytail-review` (ponytail) | simplifier | built-in five-step ladder |
| prose | `humanizer` (humanizer) | report narrative, commit message, PR body | drafts used as written |

Nothing from those projects is copied into this repository.

## Install

```bash
claude plugin marketplace add /path/to/nic-marketplace
```

```bash
claude plugin install the-factory@nic-marketplace --scope user
```

Then run `/the-factory:setup` once, and `/the-factory:init` in a repository or a workspace folder. Use `--scope local` to enable the plugin for one project only. Requires `python3` on the path for the gate.

## Watching agents in rex

When a command runs in a rex terminal pane (`REX_BLOCK` is set), every agent it dispatches starts as its own Claude Code session in its own pane, next to the orchestrator, and the pane is closed once its result is recorded. Outside rex, or with `panes: off` in `PROJECT.md`, agents run as in-process subagents. Nothing else changes: same briefs, same work files, same gate.

- A pane agent runs under your own Claude Code settings. If it stops on a permission prompt, the orchestrator tells you which pane is waiting and you answer there.
- There is no cap on panes: a wave of six tasks opens six. They stack three to a column to the right of the orchestrator. Open panes are listed in `STATE.md`, so a restarted session can settle or close them.
- `init` uses panes too. The standalone commands and `/the-factory:librarian` use them when a factory home is found, and in-process subagents otherwise.

## Limits and known gaps

- Model and effort defaults live in each agent's frontmatter; the planner may raise an implementer to opus per task.
- `max-attempts`, `max-fix-rounds` and `ship-squash` are set per repository in `PROJECT.md`. `large-change-lines` (default 1000) is the size above which the report's summary says the change is larger than one review usually holds.
- There is no general code-review agent, by design. A verdict comes only from running something; what the verifier sees by reading goes to the report as `Consider:`, `Nit:` or `FYI:` notes and never opens a fix round. The labels and the size guidance follow Google's [eng-practices](https://github.com/google/eng-practices).
- rex pane mode and the librarian have not been exercised end to end. A pane agent that stops on a permission prompt is noticed only when its wait times out (`pane-timeout-minutes`), unless you see it first.
- The wiki has no lint or consolidation pass yet. The librarian updates pages in place and changes at most five per ingest.
- Whether an `ask` from a hook still prompts in every permission mode is not documented, which is why the gate denies in `bypassPermissions`.
