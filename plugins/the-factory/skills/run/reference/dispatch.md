# Dispatching agents

Used by both `/the-factory:spec` (librarian, explorer, spec-critic) and `/the-factory:run` (the rest). Agents are addressed as `the-factory:<role>`. They share nothing with you or with each other except the brief you write and the files you point to. What you leave out of a brief is as deliberate as what you put in.

## Roster

| role | default model / effort | writes |
| --- | --- | --- |
| explorer | haiku / low | work file |
| librarian | haiku / low | work file, and the wiki in ingest mode |
| spec-critic | fable / high | work file |
| planner | opus / medium (fable / `high` when scale is L) | work file |
| implementer | sonnet / high, or as the task row says | owned files in its work dir, commits |
| test-writer | sonnet / medium | owned test paths in its work dir, commits |
| simplifier | sonnet / medium | files in one repository's topic diff, commits |
| verifier | opus / high | work file |
| risk-reviewer | opus / high | work file |

Pass `model` and `effort` to the Agent tool only where the task row or this table differs from the agent's own default (the planner at scale L; an implementer the planner raised to opus). This instruction is your authority to set them. Do not use the Agent tool's own worktree isolation: you create task worktrees yourself (`build.md`, step 3), so that it works the same in a single repository and in a workspace.

## How an agent is started

There are two ways, with the same briefs and the same rules either way:

- **Agent tool** (default): spawn `the-factory:<role>` with the brief as its prompt.
- **rex pane**: when the session runs inside rex (`REX_BLOCK` is set) and PROJECT.md does not say `panes: off`, every agent runs as its own Claude Code session in its own pane, so the human can watch it. Read `panes.md`, next to this file, and follow it for starting, awaiting and closing.

Check once per session which applies, say which in one line to the human, and use it for every agent.

## Brief

Every brief starts with this header, then the role's inputs. All paths are absolute and physical.

```
Topic: <topic>    Task: <id>    Language: <en|ko>
Project profile: H/.the-factory/PROJECT.md
Work file: H/.the-factory/<topic>/work/<id>-<role>.md
Repo: <name from the profile>    Work dir: <the repository, or the task's worktree>
```

Agents that change or run code get exactly one `Repo` and `Work dir`. The planner, spec-critic, verifier and risk-reviewer get a table of every repository instead: name, path, and for the last two, `base` and `head`.

Give each role exactly these inputs:

| role | give | never give |
| --- | --- | --- |
| librarian | `Wiki: <absolute path>` and `Mode`. Query: the request and the questions it raises. Ingest: `Sources` (the topic's `spec.md` and every `attempts/` file) and `As-of: <repo>=<short sha>` per repository | work files; anything not approved by the human |
| explorer | numbered questions about one repository; the librarian's `Leads`, marked `Leads to confirm` | the spec draft's intended answers |
| spec-critic | path to `spec.md`; paths to the explorers' and the librarian's work files | - |
| planner | path to `spec.md`; explorers' work files; the librarian's work file if one exists; scale; the repository table. On a re-plan also: the current task table, and the feedback items or merge conflict that caused it | implementers' work files |
| implementer | from the planner: its task brief and the contracts it is party to. From the spec, pasted as text: the Constraints section and its own requirement sections. For a fix task: per failure the AC text, the verifier's command, expected vs actual, location; and the previous fix's work file when the same AC failed before | the whole spec; other tasks' briefs or work files; the verifier's full report |
| test-writer | its task brief, contracts, pasted Constraints and requirement sections, owned test paths | anything written by an implementer of this topic; the wiki |
| simplifier | one repository's `base` and `head`; the spec's Constraints; the public interfaces the spec names, including those other repositories depend on; `Simplify skill: <resolved name or none>` | - |
| verifier | path to `spec.md`; every repository's `base` and `head`; `Baseline: <path>` for a repository that has a baseline file | every work file, every earlier verdict, `attempts/`, the wiki, your own opinion of the result |
| risk-reviewer | every repository's `base` and `head`; the spec's Goal and Constraints | implementers' and the verifier's work files |

The verifier's value is that it has not heard the builders' account. Keep it that way even when it would save time. The wiki is part of that account: it is written from earlier builds, so neither the verifier nor the test-writer is ever pointed at it.

## Parallel work

- Tasks run in parallel only if their rows say `parallel: yes` and their `after` tasks are merged.
- Tasks in different repositories never collide on files; tasks in the same repository are separated by worktrees.
- Spawn a wave in a single message.
- Set each task to `running` in `STATE.md` before the spawn, not after.

## Returns

An agent's reply is a pointer, not the result. For each return:

1. Record `status` and the work file path in the task row. Append a `LOG.md` line.
   An implementer, test-writer or simplifier that says `DONE` is `DONE` only if git agrees: `git -C <Work dir> log --oneline <HEAD before dispatch>..HEAD` shows at least one commit, and `git -C <Work dir> status --porcelain -- <owned paths>` is empty. Otherwise record `PARTIAL` and treat it as such. Note the `Work dir`'s HEAD before each dispatch for this. A simplifier that found nothing to change is the one exception to the commit rule.
2. Read the work file only as far as your next decision needs.
3. `BLOCKED` or `PARTIAL`: decide from the reason.
   - Needs a file it does not own, a change in another repository, or a contract is wrong: back to the planner with the reason.
   - Needs a decision: ask the human.
   - Otherwise: one retry with a sharper brief; on a second failure, raise the model one tier. A third failure goes to the human.

Never hand one agent's reply to another as fact without the file behind it.
