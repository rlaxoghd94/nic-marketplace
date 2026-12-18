# the-factory

A Claude Code plugin that takes a request from spec to a verified change, and stops for a human decision before anything is pushed.

한국어 문서: [README.ko.md](README.ko.md)

## Pipeline

| # | Step | Who |
| --- | --- | --- |
| 1 | Draft a spec with testable acceptance criteria | spec author (`/the-factory:spec`), explorer |
| 2 | Attack the spec, then interview the human | spec-critic, spec author |
| 3 | Split the work and assign agents, models and effort | planner |
| 4 | Build, in parallel worktrees where the plan allows | implementer, test-writer |
| 5 | Reduce the merged change, then verify it against the spec | simplifier, verifier, risk-reviewer |
| 6 | Report with evidence and ask for approval | orchestrator |
| 7 | Classify feedback as a spec change or an implementation defect | orchestrator |
| 8 | Repeat 3 to 7 until approved or a limit is reached | |
| 9 | Commit, push and open a PR, on the human's command | `/the-factory:ship` |

The spec author and the orchestrator are main sessions, and they may be different sessions: the spec can be written in one terminal on the strongest model and built in another, because all state is on disk. Neither writes product code, and only they talk to you. The orchestrator never edits the spec; feedback that changes requirements goes back to `/the-factory:spec`.

### The flow when nothing goes wrong

One topic from request to pull request, with no failed check and no feedback round. Rounded boxes are you, hexagons are checks run by code (`scripts/check.py`, `hooks/gate.py`), and plain boxes are agents or the main session. When a check fails or you reject a report, the flow goes back as steps 7 and 8 above describe.

```mermaid
flowchart LR
    subgraph SPEC["/the-factory:spec"]
        direction TB
        A1["explorer scouts the code<br/>librarian recalls the wiki"] --> A2["spec author drafts spec.md<br/>with testable acceptance criteria"]
        A2 --> A3["spec-critic attacks the spec"]
        A3 --> A4(["You answer the interview"])
        A4 --> A5["spec confirmed"]
    end

    subgraph RUN["/the-factory:run"]
        direction TB
        B1["planner splits the work:<br/>tasks, owners, models"] --> G1{{"plan gate:<br/>every AC covered, no overlap"}}
        G1 --> B2["topic branch and baseline<br/>in each repository"]
        B2 --> B3["implementers and test-writers build,<br/>in parallel worktrees"]
        B3 --> G2{{"task gate, per task:<br/>DONE, committed, only owned files"}}
        G2 --> B4["merge tasks,<br/>integration check"]
        B4 --> B5["simplifier reduces the change"]
        B5 --> B6["verifier runs every AC<br/>risk-reviewer when needed"]
        B6 --> G3{{"verify gate:<br/>one verdict with evidence per AC,<br/>for the current commit"}}
        G3 --> B7["orchestrator writes the report"]
        B7 --> G4{{"report gate:<br/>report equals the verdict and the code"}}
        G4 --> B8(["You read the report and approve"])
        B8 --> G5{{"report gate again,<br/>then the approved tree is recorded"}}
    end

    subgraph SHIP["/the-factory:ship"]
        direction TB
        C1["shape the commits"] --> G6{{"push gate:<br/>approved, tree unchanged"}}
        G6 --> C2(["You confirm the push"])
        C2 --> C3["push, open the pull request"]
        C3 --> C4["librarian files what was learned<br/>in the wiki"]
    end

    SPEC --> RUN --> SHIP
```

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

It shows every topic's phase and attempts, the agents of the current attempt with their model, effort and working directory, the open rex panes, and what is waiting on you, and it opens each attempt's report as a page. It updates on its own as the files change. It reads `.the-factory/` and `rex` and nothing else: no hook, and it writes no factory file. Approve and Reject on a report only copy the reply and focus the orchestrator's pane, because a decision still has to be typed there by you. It is `skills/dashboard/server.py`, Python standard library only, on 127.0.0.1. While the verifier runs it shows how many criteria are judged so far. A report waiting for your decision is run through the same `report` gate the orchestrator uses, and the page says so when it no longer matches the verifier's result or the current code. A pane whose screen has not changed for ten minutes, and a topic in a working phase with no recorded progress for `pane-timeout-minutes`, appear under "Waiting on you".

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
| implementer | One task in one repository, inside the files it owns | owned files | sonnet / high |
| test-writer | Tests from the spec, not from the code | owned test paths | sonnet / medium |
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
| The plan covers the spec before anything is built | `scripts/check.py <home> <topic> plan` must exit 0 after planning and every re-plan: every AC is covered by a task, every task names one registered repository and the files it owns, and no two parallel tasks of a repository may own the same file |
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
    work/               agent outputs for the current attempt; emptied when it closes
    wt/<task>/          git worktree of a task running in parallel; removed after its merge
```

In single mode `init` keeps this folder out of git through `.git/info/exclude` unless you choose to track it. In every registered repository it also writes `.git/info/the-factory-home`, which is how the gate and the commands find the home. After shipping, a topic keeps only `spec.md`, its final report and a short `STATE.md`.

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
