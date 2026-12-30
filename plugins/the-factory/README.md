<h1 align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="skills/dashboard/ui/logo/lockup-dark.svg">
    <img src="skills/dashboard/ui/logo/lockup-light.svg" alt="the-factory" width="420">
  </picture>
</h1>

<p align="center">A Claude Code plugin that takes a request from spec to a verified change,<br>and stops for a human decision before anything is pushed.</p>

<p align="center"><b>English</b> · <a href="README.ko.md">한국어</a></p>

## Pipeline

| # | Step | Who |
| --- | --- | --- |
| 1 | Draft a spec with testable acceptance criteria; when the topic changes a screen, describe it and build mocks for the human to pick from | spec author (`/the-factory:spec`), explorer, designer |
| 2 | Attack the spec, then interview the human | spec-critic, spec author |
| 3 | Split the work and assign agents, models and effort | planner |
| 4 | Build: acceptance tests for each AC first, then the code that passes them, in parallel worktrees where the plan allows | test-writer, implementer |
| 5 | Reduce the merged change, then verify it against the spec | simplifier, verifier, risk-reviewer, ui-reviewer |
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
| `/the-factory:drop <topic> [reason]` | Give a topic up. It is marked `dropped` and its panes are closed; branches and files stay, and `/the-factory:spec <topic>` takes it up again |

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

### Regular health check

`check-health` looks at a codebase rather than at one change. It reports what to fix, by severity, and fixes nothing. The first check reviews all of the code; later ones only what changed. So the first check of a repository costs the most, and a check of unchanged code starts no agent. The one exception is a group of files whose reading, confirmation or connection check failed the last time: it is read again.

| Command | What it does |
| --- | --- |
| `/the-factory:check-health [path]` | The full check. On a first check it shows the size and a cost estimate, and asks before the review starts |
| `/the-factory:check-health autopilot [path]` | The same check without a single question, for when nobody is there to answer |
| `/the-factory:check-health scan [path]` | Only the script's part: lint and open items and, once a first check with a factory home has made the map, how much a check would read, with a cost estimate. No agent, and `HEALTH.md` is not changed |
| `/the-factory:check-health ignore <id> <reason> [path]` | Move an open item to the ignored list, with your reason. It is not reported again. The path is written with a `/` here, like `./api` |

How a check runs. A script, `scripts/health.py`, decides what is read and remembers the results; the health-reviewer agents read and judge, up to six at a time.

1. **Map.** One agent writes down what the project does, where it starts, which areas it has, which files are its settings, and what is not looked at. You can edit this file, `map.md`.
2. **Review.** The script splits the code into groups of files, about 150 KB each; the report calls such a group a unit. What others import comes first. The agent that reads a unit also leaves a short summary of what the unit offers and what it expects from its callers, and the reviews of the units that use it check their calls against that. Units where requests come in, with the project's own rules, or that talk to other systems are read twice by different agents, and a third time when the second reading found something new that was confirmed.
3. **Confirm.** Another agent tries to refute each finding. Of the agents' findings, only those it confirms are reported. An open item that an agent found is closed as solved only after the same test.
4. **Report.** The ten most serious items, how much was read, what was not checked and why, and the cost.

The script finds three kinds of problem itself, without an agent: violations of a lint rule (one item per rule, for the ten most frequent), areas that import each other in a ring, and Python functions over 80 lines or 15 branches. They are always P2, no agent confirms them, and they close when the script no longer finds them.

On a later check, a unit with a changed file is reviewed again for that file. When this changes the summary, the units that use it are asked whether their calls still fit. With a factory home, a check that was cut off goes on where it stopped when you run the command again.

Only one command of `health.py` works on a repository's records at a time. If you start a second check or a `scan` of the same repository, and one of its commands meets a running one, it stops with a message that names the file `health/<repo>/lock`, and changes nothing. Run it again when the other one has ended. You need not remove that file after a crash: the next command sees that its process is gone and takes over. Between two commands, while the agents work, the lock is free, so do not run two full checks of the same repository side by side: they would share the tasks of one check.

**Cost.** Every figure shown before a check is an estimate. The low end is the number of readings times $0.30. The high end is the number of agent runs the check may take in total times $0.80: the readings, third readings, a confirmation of each, the checks of connections between units, and one update of the map. Readings that go on because an agent did not finish a file, and work that is repeated after a mistake, are not in it. The two amounts per run are guesses, not measurements, because no real agent has run with this version's agent definition yet. The number of units follows from the map, so on a first check the one agent that makes the map runs before the question. The report ends with what the agents cost, taken from Claude Code's transcripts.

**Scheduling.** The skill sets up no schedule. You can schedule `/the-factory:check-health autopilot` yourself, for example once a week. Whether a scheduled task can start the command has not been tried yet. Without questions, a first check spends its full cost unasked.

With a factory home, the results are kept in `.the-factory/`:

- `HEALTH.md` has a section per repository with all open and ignored items. You may edit or delete it.
- `health/<repo>/` has the map, the summaries and the state of the review. Without this folder the next check starts from the beginning. Whether to commit it follows the same rule as `HEALTH.md`: `init` keeps `.the-factory/` out of git in single mode unless you chose to track it.

A line in `HEALTH.md` or `map.md` that cannot be read stops the check; the message names the line and the file is left as it is. A linked worktree uses the section of its repository, in the repository's own home. A repository without a row in the Repos table of `PROJECT.md` is named by its path from the home, like `work/api`; when that name is taken, the check stops and asks for a row. An item that an agent found also goes when its file was deleted, an ignored one when its file or function was, and the report names both. This needs the deletion to be visible in the history since the last check; otherwise the item may be on another branch or was never committed, and it is kept until you delete its row. Without a home the check still runs, in a temporary folder that it names at the end, but the next check starts over in a new folder, costs the same again, and `ignore` does not work.

What it does not check:

- Documentation that explains the project to people is listed in the map as not looked at. Text that the program or an agent acts on, such as prompts, skills and templates, is reviewed.
- Images, fonts, lock files, binaries, generated files (`linguist-generated`) and the factory's own `.the-factory/` are left out. Tests are not reviewed on their own; the reviewers open them when they need to.
- It runs no tests, does not start the app, does not look up vulnerable dependencies, and does not follow a request through the whole program from end to end.
- The linter is the `lint` command in `PROJECT.md`, else ruff or ESLint when the repository has settings for it, else ruff's bug rules for Python. While a reviewed Python, JavaScript or TypeScript file has a syntax error, the lint items for that language stay as they are, and so do all ignored lint items, since the linter cannot tell what else is in the file. A broken file that is not reviewed, such as a test's sample, holds nothing up. Imports are read for Python, Kotlin, Java, JavaScript and TypeScript; long functions are measured for Python only. The imports of a file over 512 KB, or with a line over 5000 characters, are not read.
- Submodules are left out, since they are repositories of their own, and so are files whose names have a line break in them or a space at an end. The report names both.
- Whatever could not run or was not read is listed in the report as not checked.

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

The dashboard has six screens, and each counts one kind of thing, because tasks run side by side and one topic can hold several states at once.

| Screen | One line is | It answers |
| --- | --- | --- |
| Sidebar | a topic, under the most urgent state in it: Waiting on you, Working or Shipped; a topic you gave up with `/the-factory:drop` sits under Dropped and counts as neither waiting nor working. Inside a topic, the tabs under its name (Tasks, Review, Cost and history) change what is shown below and leave the head as it is. Its second line says what is mixed inside, such as `1 waiting · 2 working · 2/6 done` | which topic to look at |
| Inbox (the first screen) | something that needs your answer, from every topic: a permission prompt with what the pane shows, a report to decide on, a blocked task, an open spec interview, an approved topic that is not shipped, a run with no recorded progress | what you have to do now |
| Topic | a task, under Waiting on you, Working, Next or Done. A running task shows the newest line of its pane; pressing a row shows that task in the panel beside the list: its result, what its work file reports for each acceptance criterion, the files it owns and its brief. Above them: the six steps, the attempts as bars, the budget. Below: when each agent ran and when the topic waited on you, on one time axis. Beside them: events, the spec, the reports, and the run's raw state | what is going on in this topic |
| Review (one per attempt) | a changed file, grouped by the task that owns it. The middle shows that file's diff, with what the report says about a line (risks, review notes, where to look first) under that line. The right holds the report: summary, criteria with their evidence, risks, the checks only you can do, and, when the change touched screens, Screens: the ui-reviewer's nine checks, its findings, what it noticed, and the screenshots it took. Mark files as read to see how many lines are left; click a line number to leave a note, and Give feedback collects the notes | whether to approve |
| Health | an open item of the last `/the-factory:check-health` of each repository: its severity, title and location. Beside the list, the chosen item: the problem, what to do, the lines of code it rests on, how it was found and the command that dismisses it. The number in the sidebar counts the P0 and P1 items; they do not wait on you, so they are not in the inbox | what to fix in the code |
| Cost and history | a topic: its attempts, cost, share of the budget, time and the role that cost most | where time and money went |

A done task's row has View changes, which opens the review screen on what is merged so far, filtered to that task, before any report exists. The tab title counts what waits on you, and the inbox can turn on browser notifications for new items while the tab is in the background.

Everything is read from files the run already writes (`spec.md`, `STATE.md`, `LOG.md`, the planner's work file, each task's work file, `attempts/`, `usage.jsonl`), from `HEALTH.md`, from `rex`, and, for changes, from git with read-only commands at the commits the report names. The dashboard has nothing summarised by a model; the texts it shows were written before, some of them by agents, such as the title, problem and fix of an item in `HEALTH.md`. A field a file does not have is left empty. No copy of a diff is kept: the file list is `git diff --numstat`, a file's diff is read when you open it, and a file belongs to the task whose `owns` matches it. Read marks and notes stay in your browser. It updates on its own as the files change. There is no hook, and it writes no factory file. Approve and Give feedback only copy the reply and focus the orchestrator's pane, because a decision still has to be typed there by you. It is `skills/dashboard/server.py`, Python standard library only, on 127.0.0.1. While the verifier runs it shows how many criteria are judged so far. A report waiting for your decision is run through the same `report` gate the orchestrator uses, and the review says so when it no longer matches the verifier's result or the current code. A pane whose screen has not changed for ten minutes, and a topic in a working phase with no recorded progress for `pane-timeout-minutes`, count as waiting on you.

#### Time and cost

Every agent run is recorded in `<topic>/usage.jsonl`: which task and role, how long it ran, its tokens (input, cache write, cache read, output) and its cost. `scripts/usage.py` reads them from Claude Code's own session transcripts after each return, so nothing is asked of the agent. A pane agent is started with a session id the orchestrator chose (`claude --session-id`); an in-process agent is found among the session's subagents by its role and the work file its brief names. The orchestrator's own session is counted too, from one phase change to the next, so the topic total includes spec, planning, merging and the report.

Cost is an estimate at the list prices in `usage.py` (with the date they were checked), counted once per reply. For a pane session that has ended, Claude Code's own total is used instead: it also counts side calls such as titles and web page summaries, which leave no usage in the transcript and make the estimate run 0 to 5 percent low. Either way it is not a bill; on a subscription it is what the same tokens would cost on the API. A Claude model that `usage.py` does not list yet is looked up on the public [pricing page](https://platform.claude.com/docs/en/about-claude/pricing) when its run is recorded; the request carries nothing about you or the run, and the prices are cached in `~/.cache/the-factory/prices.json`. If the lookup fails, or the model still has no known price, it adds its tokens and no cost, and the page says so.

A topic's screen always shows what it has cost so far. The Cost and history screen shows each topic's estimated cost, agent time, the time from the first run to the last and, per topic, a breakdown by role and model; a task's row on the topic screen shows its own time and cost (a retried task adds its runs up). Agent time adds up runs that ran side by side, so it is longer than the wall clock when tasks run in parallel; the page shows both. With `topic-budget-usd` set in `PROJECT.md`, each topic is shown against that budget, marked at 80 percent and when it is over; the budget warns and stops nothing. The report gets the same totals in its `Time and cost` section. `usage.jsonl` survives `/the-factory:ship`.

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
| designer | When a topic changes what a person sees: each screen's elements, states and flow for the spec, and one to three static HTML mocks that follow the repository's own screens, `DESIGN.md` and tokens, with screenshots. Where the repository has no precedent, six layout defaults decide (one main action, related things together, details folded away, choices shown, forgiving input, progress shown). The human picks one; it is kept in the topic folder as `mock/` | work file, `work/mock/` | opus / high |
| spec-critic | Gaps and unverifiable criteria in the spec, including documentation a requirement leaves stale and a screen change with no screen description or mock | work file | fable / high |
| planner | Tasks, file ownership, agent and model assignment | work file | opus / medium; fable / high at scale L |
| implementer | One task in one repository, inside the files it owns: acceptance tests first when no test-writer wrote them, the code, then detail tests | owned files | sonnet / high |
| test-writer | Acceptance tests from the spec, before the code exists | owned test paths | sonnet / medium |
| simplifier | Smaller diff, same behaviour | topic diff | sonnet / medium |
| verifier | Verdict per acceptance criterion, by execution; up to five labelled review notes from reading, which change no verdict | work file | opus / high |
| risk-reviewer | Security, data, deployment and dependency risk | work file | opus / high |
| ui-reviewer | Opens the running app in a headless browser at each configured width when a change touches a repository's UI paths, and checks a fixed list: errors, sideways scroll, states (including those behind a click, typed input or a request that fails, which it enters in the browser), keyboard, contrast, target size, clipped text, names, tokens, and whether the built screens hold what the approved mock holds, where it holds it. A new finding opens a fix task; what it merely notices does not | work file, screenshots in `work/ui/` | sonnet / high |
| health-reviewer | For `/the-factory:check-health` only: one task at a time: map the project, review a group of files and answer for its open items, try to refute what another reviewer found, or check a group's calls after something they use changed. Up to six run at once | work file | sonnet / medium |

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
| The plan covers the spec before anything is built | `scripts/check.py <home> <topic> plan` must exit 0 after planning and every re-plan: every AC is covered by a task, every task names one registered repository and the files it owns, no two parallel tasks of a repository may own the same file, and an implementer that shares an AC with a test-writer comes after it and owns none of its tests. A mock the spec names as approved must be in the topic folder |
| A task changes only the files it owns | `scripts/check.py <home> <topic> task <id> --since <commit>` must exit 0 before a task counts as done and is merged: the work file says `DONE`, there is a commit, nothing owned is left uncommitted, and every changed file matches the task's `owns`. A fix task must also name its root cause |
| A verdict is acted on only when it is complete and current | `scripts/check.py <home> <topic> verify` must exit 0 before the orchestrator acts on a verifier's result: every AC of the spec has exactly one verdict, every `PASS` and `FAIL` carries evidence, `STATUS` agrees with the rows, and each repository's judged head is the current tip of its topic branch, read by name so a branch checked out in another worktree needs no extra registration |
| The report says what the verifier said, about the code as it is | `scripts/check.py <home> <topic> report` must exit 0 after the report is written and again before an approval is recorded: the AC table equals the verifier's, and `head` and `tree` are current |
| A screen review is acted on only when it is complete and current | `scripts/check.py <home> <topic> ui` must exit 0 before the orchestrator acts on a ui-reviewer's result: each of the ten checks has exactly one verdict, the screens were compared with the approved mock when the spec names one, every `PASS` and `FAIL` carries evidence, every `FAIL` has a finding that says what was seen, `STATUS` agrees with the rows, and the judged heads are the current tips. The `report` gate then requires the report to carry that table unchanged |
| In a pane, an agent is finished only when its work file says so | `scripts/await_work.py` waits for a work file newer than the brief with a `STATUS` that ends that role's work; a file that merely exists, says `RUNNING`, or is left from an earlier round does not count |
| A health check that went wrong does not change the ledger | only `scripts/health.py save` and `ignore` write `HEALTH.md`. `take` refuses a health-reviewer's work file that breaks the format or names a file or line that does not exist; `save` refuses while tasks are left, and when it cannot read the ledger or the map |
| Test independence, no behaviour change in simplification | agent instructions only |

The gate is active under a factory home and inside every repository `init` registered, including when you reach one by its real path instead of the workspace symlink. It matches command text, so it is a guard against mistakes and not a sandbox: a subagent with `Bash` could still write files through shell redirection or reach the remote through a script. Protect the default branch on the remote as the second layer.

## Files in the home

```
.the-factory/
  PROJECT.md            language, mode, repositories and their commands, integrations, wiki location, limits
  wiki/                 the librarian's pages: index.md, log.md, decisions/, map/, gotchas/
  HEALTH.md             check-health's ledger: open and ignored items
  health/<repo>/        what check-health remembers: map.md, a summary per reviewed group of files, state.json
  work/                 files of runs outside a topic; those of a check are in health-<repo>/ until it is saved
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
| design | `impeccable` | the designer's mocks; implementer tasks the planner marks `UI: yes` | the repository's own screens, `DESIGN.md` and tokens only |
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
- `max-attempts`, `max-fix-rounds` and `ship-squash` are set per repository in `PROJECT.md`. `large-change-lines` (default 1000) is the size above which the report's summary says the change is larger than one review usually holds. `topic-budget-usd` (unset by default) is the cost per topic the dashboard measures each topic against.
- There is no general code-review agent, by design. A verdict comes only from running something; what the verifier sees by reading goes to the report as `Consider:`, `Nit:` or `FYI:` notes and never opens a fix round. The health-reviewer reads code outside any topic, and its findings are a list to pick from, not a verdict. The labels and the size guidance follow Google's [eng-practices](https://github.com/google/eng-practices).
- `check-health` has not been run with real agents since it was rebuilt in 1.7.0; its scripts are tested with work files written by hand. Its cost, and how many of its findings are right, are not known yet.
- rex pane mode and the librarian have not been exercised end to end. A pane agent that stops on a permission prompt is noticed only when its wait times out (`pane-timeout-minutes`), unless you see it first.
- The wiki has no lint or consolidation pass yet. The librarian updates pages in place and changes at most five per ingest.
- Whether an `ask` from a hook still prompts in every permission mode is not documented, which is why the gate denies in `bypassPermissions`.
