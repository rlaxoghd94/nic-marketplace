# Dispatching agents

Used by both `/the-factory:spec` (librarian, explorer, designer, spec-critic) and `/the-factory:run` (the rest). Agents are addressed as `the-factory:<role>`. They share nothing with you or with each other except the brief you write and the files you point to. What you leave out of a brief is as deliberate as what you put in.

## Roster

| role | default model / effort | writes |
| --- | --- | --- |
| explorer | haiku / low | work file |
| librarian | haiku / low | work file, and the wiki in ingest mode |
| designer | opus / high | work file; mocks and their screenshots under `work/mock/` |
| spec-critic | fable / high | work file |
| planner | opus / medium (fable / `high` when scale is L) | work file |
| implementer | sonnet / high, or as the task row says | owned files in its work dir, commits |
| test-writer | sonnet / medium | owned test paths in its work dir, commits |
| simplifier | sonnet / medium | files in one repository's topic diff, commits |
| verifier | opus / high | work file |
| risk-reviewer | opus / high | work file |
| ui-reviewer | sonnet / high | work file; screenshots under `work/ui/`, through the probe |

Pass `model` and `effort` to the Agent tool only where the task row or this table differs from the agent's own default (the planner at scale L; an implementer the planner raised to opus). This instruction is your authority to set them. Do not use the Agent tool's own worktree isolation: you create task worktrees yourself (`build.md`, step 3), so that it works the same in a single repository and in a workspace.

## How an agent is started

Spawn `the-factory:<role>` with the Agent tool, the brief as its prompt.

You do not decide between the Agent tool and rex panes; the gate does. When the session runs inside a working rex and PROJECT.md does not say `panes: off`, the gate refuses the Agent tool for the-factory agents and says so. From then on read `panes.md`, next to this file, and start, await and close every agent as it describes. The briefs and the rules are the same either way. Outside rex the gate stays out of it and agents run in-process.

## Brief

Every brief starts with this header, then the role's inputs. All paths are absolute and physical.

```
Topic: <topic>    Task: <id>    Language: <en|ko>
Project profile: H/.the-factory/PROJECT.md
Work file: H/.the-factory/<topic>/work/<id>-<role>.md
Repo: <name from the profile>    Work dir: <the repository, or the task's worktree>
```

Agents that change or run code get exactly one `Repo` and `Work dir`. The planner, spec-critic, verifier and risk-reviewer get a table of every repository instead: name, path, and for the last two, `base` and `head`. The ui-reviewer gets that table for the repositories whose UI paths changed only.

Give each role exactly these inputs:

| role | give | never give |
| --- | --- | --- |
| librarian | `Wiki: <absolute path>` and `Mode`. Query: the request and the questions it raises. Ingest: `Sources` (the topic's `spec.md` and every `attempts/` file) and `As-of: <repo>=<short sha>` per repository | work files; anything not approved by the human |
| explorer | numbered questions about one repository; the librarian's `Leads`, marked `Leads to confirm` | the spec draft's intended answers |
| designer | path to `spec.md` (the draft); the explorers' work files; per repository with screens its row of PROJECT.md's UI table; `Mock dir: H/.the-factory/<topic>/work/mock/`; `Probe: node <absolute path of scripts/ui_probe.cjs>`; `Design skill: <resolved name of the design slot, or none>`. On a change: the human's words and the variant they refer to | the wiki; other topics' mocks |
| spec-critic | path to `spec.md`; paths to the explorers' and the librarian's work files; the designer's work file if one exists | - |
| planner | path to `spec.md`; explorers' work files; the librarian's work file if one exists; scale; the repository table; `Mock: H/.the-factory/<topic>/mock/` when the spec's `Mock:` line names one. On a re-plan also: the current task table, and the feedback items or merge conflict that caused it | implementers' work files |
| implementer | from the planner: its task brief (with its entry points) and the contracts it is party to. From the spec, pasted as text: the Constraints section and its own requirement sections. When a test-writer task covered its ACs: `Acceptance tests:` the `AC -> tests` lines of that test-writer's work file, already merged into its branch. For a fix task: per failure the AC text, the verifier's command, expected vs actual, location; and the previous fix's work file when the same AC failed before. When the planner's brief says `UI: yes`, or the spec has a Screens section and the task's requirements are named in one of its screens: that screen's description, pasted, `Mock: H/.the-factory/<topic>/mock/` when the spec names one, and `Design skill: <resolved name of the design slot, or none>` | the whole spec; other tasks' briefs or work files; the verifier's full report |
| test-writer | its task brief (with its entry points), contracts, pasted Constraints and requirement sections, owned test paths | anything written by an implementer of this topic; the wiki |
| simplifier | one repository's `base` and `head`; the spec's Constraints; the public interfaces the spec names, including those other repositories depend on; `Simplify skill: <resolved name or none>` | - |
| verifier | path to `spec.md`; every repository's `base` and `head`; `Baseline: <path>` for a repository that has a baseline file | every work file, every earlier verdict, `attempts/`, the wiki, your own opinion of the result |
| risk-reviewer | every repository's `base` and `head`; the spec's Goal and Constraints | implementers' and the verifier's work files |
| ui-reviewer | path to `spec.md`; per repository whose UI paths changed: `base`, `head` and its row of PROJECT.md's UI table; `Probe: node <absolute path of scripts/ui_probe.cjs>`; `Shots: H/.the-factory/<topic>/work/ui/`; `Baseline: H/.the-factory/<topic>/ui-baseline-<repo>/probe.json` where that file exists; `Mock: H/.the-factory/<topic>/mock/` when the spec's `Mock:` line names one | every work file, every earlier verdict, `attempts/`, the wiki, your own opinion of the screens |

The verifier's value is that it has not heard the builders' account. Keep it that way even when it would save time. The wiki is part of that account: it is written from earlier builds, so neither the verifier nor the test-writer is ever pointed at it.

## Parallel work

- Tasks run in parallel only if their rows say `parallel: yes` and their `after` tasks are merged.
- Tasks in different repositories never collide on files; tasks in the same repository are separated by worktrees.
- Spawn a wave in a single message.
- Set each task to `running` in `STATE.md` before the spawn, not after.

## Returns

An agent's reply is a pointer, not the result. For each return:

1. Record `status` and the work file path in the task row. Append a `LOG.md` line.
   Note the `Work dir`'s HEAD before each dispatch. An implementer or test-writer that says `DONE` is `DONE` only if the task gate agrees:

   ```sh
   python3 "${CLAUDE_PLUGIN_ROOT}/scripts/check.py" <H> <topic> task <id> --since <HEAD before dispatch>
   ```

   Record the run's time and cost, for every agent and every return, `DONE` or not:

   ```sh
   python3 "${CLAUDE_PLUGIN_ROOT}/scripts/usage.py" record <H> <topic> --task <id> --role <role> --work <work file>
   ```

   It reads the agent's Claude Code transcript (a pane's, from the session id noted at its start; else this session's subagent that was given that work file) and appends one line to `<topic>/usage.jsonl`. It exits 1 when it finds no transcript: put its message in `LOG.md` and go on. Time and cost never decide anything about a task.

   Add `--fix` for a fix task. It exits 0 when the work file says `DONE` (and, with `--fix`, names a root cause), the task committed something since that commit, left nothing it owns uncommitted, and changed only files its `owns` matches. Any other exit: record `PARTIAL` and treat it as such; the printed lines are the reason. A file outside `owns` goes back to the same agent once, to take that change out or report `BLOCKED`; you do not widen `owns` yourself.
   A simplifier has no task row: it is `DONE` only if `git -C <Work dir> log --oneline <HEAD before dispatch>..HEAD` shows a commit and `git -C <Work dir> status --porcelain` is empty, or it found nothing to change.
2. Read the work file only as far as your next decision needs.
3. `BLOCKED` or `PARTIAL`: decide from the reason.
   - Needs a file it does not own, a change in another repository, or a contract is wrong: back to the planner with the reason.
   - Needs a decision: ask the human.
   - Otherwise: one retry with a sharper brief; on a second failure, raise the model one tier. A third failure goes to the human.

Never hand one agent's reply to another as fact without the file behind it.
