---
name: help
description: Show the-factory's commands with their arguments, and where each topic in the current factory home stands. Use /the-factory:help when you do not remember what to type next.
argument-hint: "[command]"
disable-model-invocation: true
---

Arguments: `$ARGUMENTS`

Show the human what they can run. Change nothing and dispatch no agent.

Answer in the home's `language` if a factory home is found (the nearest ancestor with `.the-factory/PROJECT.md`, or the path in `<git-common-dir>/info/the-factory-home`); otherwise in the language the human is writing in. Command names and arguments stay as written.

## 1. Commands

Show these tables. If the argument names one command, show only its row and one example.

Pipeline, in order:

| Command | Arguments | What it does |
| --- | --- | --- |
| `/the-factory:setup` | | Check this machine: required and recommended tools and skills, with install commands |
| `/the-factory:init` | `[single\|workspace] [path] [refresh]` | Set up a home: language, repositories and their commands, integrations |
| `/the-factory:spec` | `<topic> [request]` | Write or revise the spec with you until you confirm it |
| `/the-factory:run` | `<topic>` | Plan, build, simplify, verify, and report for your approval; resumes from saved state |
| `/the-factory:ship` | `<topic> [pr]` | After your approval: commit, push, and with `pr` open pull requests |
| `/the-factory:drop` | `<topic> [reason]` | Give a topic up: it stops counting as working or waiting; branches and files stay |

On their own, in any repository, no `init` needed:

| Command | Arguments | What it does |
| --- | --- | --- |
| `/the-factory:simplify` | `[path] [uncommitted\|staged\|branch\|a..b]` | Reduce a change without altering behaviour |
| `/the-factory:verify` | `<spec path \| topic> [path] [target]` | Check a change against a spec, criterion by criterion |
| `/the-factory:risk` | `[path] [uncommitted\|staged\|branch\|a..b]` | Review a diff for security, data and deployment risk |
| `/the-factory:critique` | `<document path \| topic> [path]` | Find gaps and unverifiable criteria in a spec |
| `/the-factory:check-health` | `[path]` | Map the project, have agents review all of its code, confirm each finding with a second agent, and report what to fix by severity. The first check reviews everything, so it costs the most, and asks before starting. With a home, later checks review only what changed |
| `/the-factory:check-health` | `autopilot [path]` | The same check without any question, for when nobody is there to answer. It sets up no schedule, and a first check spends its full cost unasked |
| `/the-factory:check-health` | `scan [path]` | Lint results and open items. Once a first check has made the map of the project, which needs a home, also how much a check would read, with a rough cost estimate. Starts no agent |
| `/the-factory:check-health` | `ignore <id> <reason> [path]` | Stop reporting an item of `HEALTH.md`; needs a home. The path is written with a `/` here, like `./api` |

Watching, in a factory home:

| Command | Arguments | What it does |
| --- | --- | --- |
| `/the-factory:dashboard` | `[stop] [port]` | Open the live dashboard in the browser, or stop it. `Health` shows the open items of the last health checks |

Memory, in a factory home:

| Command | Arguments | What it does |
| --- | --- | --- |
| `/the-factory:librarian` | `<question>` | Ask what the wiki knows |
| `/the-factory:librarian` | `ingest <topic \| file>` | File a topic or a document into the wiki; `ship` does this by itself |
| `/the-factory:librarian` | `note <text>` | File something you state as a decision |

`path` is a repository or worktree directory; left out, the current directory is used. A target left out means your uncommitted changes if there are any (new untracked files included), otherwise the current branch against the default branch.

## 2. Where things stand

If there is a factory home, add:

- its path, `mode` and `language`, and the repositories in its profile;
- one line per topic from `.the-factory/*/STATE.md`: topic, `phase`, `next`;
- for each topic, the command that moves it forward:

| phase | next command |
| --- | --- |
| `spec`, `interview` | `/the-factory:spec <topic>` |
| `plan`, `build`, `simplify`, `verify`, `report` | `/the-factory:run <topic>` |
| `awaiting-human` | read the latest `attempts/<N>.md`, then answer in the session running `/the-factory:run <topic>` |
| `approved` | `/the-factory:ship <topic>` |
| `shipped` | nothing; a further change is a new topic |
| `dropped` | nothing; `/the-factory:spec <topic>` takes it up again |

If there is no home, say so in one line and mention `/the-factory:init`.
