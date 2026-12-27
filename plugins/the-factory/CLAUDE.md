# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## What this is

`the-factory` is a Claude Code plugin (one of the plugins in the `nic-marketplace` repo two levels up). It is almost entirely Markdown prompts: skills, agent definitions, templates. The executable code is `hooks/gate.py`, the three scripts in `scripts/`, and the dashboard server (`skills/dashboard/server.py`); all have unit tests. There is no build or lint step.

## Checking changes

The gate is a PreToolUse hook that reads one JSON payload on stdin. It has unit tests (`hooks/test_gate.py`), which build a scratch home and pipe payloads to it. Add a case there for every decision you change:

```bash
python3 -m unittest discover -s hooks -p 'test_*.py' -v
```

To try one payload by hand, pipe it from a folder that contains `.the-factory/` (otherwise it exits silently):

```bash
mkdir -p /tmp/g/.the-factory && echo '{"tool_name":"Bash","tool_input":{"command":"git push"},"cwd":"/tmp/g","agent_id":"x","agent_type":"the-factory:implementer"}' | python3 hooks/gate.py
```

Fields that change the decision: `tool_name`, `tool_input`, `cwd`, `agent_id` (set = subagent), `agent_type` (`the-factory:<role>`), `permission_mode`, and env `REX_BLOCK`. No output means allow. Any exception falls back to `ask` (fail closed). Keep it that way.

`scripts/check.py` and `scripts/await_work.py` are what the prompts run to decide that something is finished. They are read-only and standard-library only, and they parse the work-file, spec and report formats defined in `agents/verifier.md` and `templates/`:

```bash
python3 -m unittest discover -s scripts -p 'test_*.py' -v
```

The dashboard server (`skills/dashboard/server.py`) is the other piece of code. It has unit tests:

```bash
python3 -m unittest discover -s skills/dashboard -p 'test_*.py' -v
python3 skills/dashboard/server.py --home skills/dashboard/tests/fixtures/home --port 8799   # then open the URL; ui/index.html?mock=1 works without the server
```

To try the plugin end to end, install it from the local marketplace (`claude plugin marketplace add /path/to/nic-marketplace`, then `claude plugin install the-factory@nic-marketplace`) and run `/the-factory:init` in a scratch repository.

## Architecture

- **Skills (`skills/<name>/SKILL.md`)** are the slash commands. All have `disable-model-invocation: true`, so only a human starts them. Each one handles `help` and a missing argument by printing its usage. The pipeline skills are `setup`, `init`, `spec`, `run` and `ship`. `simplify`, `verify`, `risk` and `critique` run a single agent standalone and share `reference/standalone.md`. `librarian` and `help` are the others.
- **Agents (`agents/*.md`)** are the eleven subagents. Model, effort, tools and `maxTurns` live in their frontmatter. These defaults are also listed in the README Agents table, so update both together.
- **Shared procedure files** are read on demand, not inlined:
  - `skills/run/reference/dispatch.md`: what each agent may be given and how to brief it. `spec`, `run`, `ship` and `librarian` all depend on it.
  - `skills/run/reference/panes.md`: how agents run as separate Claude sessions in rex panes. `gate.py` points the model here when it denies an Agent-tool call inside rex.
  - `skills/run/phases/*.md`: the phases of `run`. `skills/spec/procedure.md` is the same for `spec`.
  - Reference them with `${CLAUDE_PLUGIN_ROOT}/...` from other skills, or `${CLAUDE_SKILL_DIR}/...` from inside the same skill.
- **Scripts (`scripts/`)**: `check.py <home> <topic> plan|task|verify|report|ui` holds the gates the orchestrator runs: `plan` after planning, `task <id> --since <commit>` before a task counts as done (`skills/run/reference/dispatch.md`), `verify` before it acts on a verdict, `ui` before it acts on a ui-reviewer's result, `report` after it writes a report and before it records an approval (`skills/run/phases/build.md`, `report.md`). `ui_probe.cjs` is the one Node script: it serves a repository's app, opens its pages in headless Chromium through the repository's own Playwright, and writes what it measured (`probe.json`) and a screenshot per page and width. With `--states <file>` it also enters states no address reaches (steps on the page, requests failed or answered on purpose) and measures and shoots each; the ui-reviewer writes that file from the spec's `reach:` notes, which the designer puts on each state. The designer runs the same script over its mocks (served from `work/mock/<variant>/`), so a mock is measured the way the built screen will be; the approved variant is copied by the spec author to `<topic>/mock/`, and the spec's `Mock:` line (`check.spec_mock`) is what the `plan` and `ui` gates read. The ui-reviewer's checks U1 to U10 are defined in `agents/ui-reviewer.md`; the probe measures seven of them and `check.py` (`UI_CHECKS`) expects all nine, so a check added or renumbered changes all three and the report templates. Its tests (`test_ui_probe.py`) need node and a Playwright on `NODE_PATH`, and skip without them. `plan` and `task` read `STATE.md`'s Tasks table by the column order in `templates/STATE.md`. It reads each repository's commit and tree from the branch named in `STATE.md`'s Repos table (`refs/heads/<branch>`), as `gate.py` does, not from what the registered path has checked out. `await_work.py` is the wait command of pane mode (`skills/run/reference/panes.md`). `usage.py` is the one script that writes: it appends each agent run's time, tokens and estimated cost to `<topic>/usage.jsonl`, read from Claude Code's session transcripts (`~/.claude/projects/*/<session>.jsonl` and its `subagents/`). A transcript repeats a reply once per content block, so it counts each `message.id` once. Its `PRICES` table carries the date it was checked against the pricing page; update both together. A `claude-*` model the table lacks is looked up on that page (`price_of`: cached in `~/.cache/the-factory/prices.json`, one try per hour) while a run is recorded, never by the dashboard, and a failed lookup must never stop a recording. A model with prices by prompt length, or fast mode, is not looked up: add it to the table by hand. Tests never reach the network. Its tests (`test_usage.py`) build fake transcripts. A condition that code can check belongs here, not in a "Done when" sentence. If you change a format in `agents/verifier.md` or `templates/`, change the script and its tests with it; `test_check.py` parses the shipped templates.
- **Dashboard (`skills/dashboard/`)**: a read-only, standard-library web server plus a vanilla JS UI in `ui/`. It imports `scripts/check.py` to show the `report` gate's answer and the verifier's progress, and uses its `owned` to say which task a changed file belongs to. A topic whose `phase` is `dropped` (set by `/the-factory:drop`) waits on nobody and is never shown as working, whatever its task table and panes still say. The three screens of a topic (`#/topic/<t>`, its review and `#/topic/<t>/cost`) share one head, `topicHead` in `app.js`, with the tabs Tasks, Review, Cost and history under the topic name; a new topic screen goes there as a tab, not as a button that replaces the page. Each screen counts one kind of thing, because tasks run side by side and a topic holds several states at once: the sidebar lists topics (the most urgent state in a topic decides its group), the inbox lists what needs the human's answer, the topic screen lists tasks, the review screen lists the changed files of one attempt, the cost screen lists topics. Keep that rule when adding to a screen. Everything comes from files the run already writes, never from a model's summary: the goal and non-goals from `spec.md`; a task's name from the planner's `### <task id> <title>` brief heading, else the brief's `Goal:` line, else the `fix task <id>: <line>` in `LOG.md`; the events from `LOG.md` (`timeline` folds started/done/merged lines together); the result from `attempts/<N>.md`; time, cost and the run lanes from `usage.jsonl`; the line under a running task from the pane's screen (`activity_line`: the newest tool call, never the spinner or a border). If one of those formats changes, the parser in `server.py` and its tests change with it; a missing file or field leaves its place empty and must not break the page. A topic's changes are read from git every time and never stored: `/api/topics/<t>/changes` is `git diff --numstat base...head` (three dots: what the branch added, not what its base did meanwhile) with the range from the attempt's report or, without `attempt`, the topic branch as it stands; `/api/topics/<t>/diff` reads one file. Only read-only git commands, with revisions checked by `is_rev` and the path passed after `--`. Read marks and notes live in the browser's localStorage. `tests/repos.py` builds scratch git repositories for the fixture home; the tests and `tests/make_mock.py` both use it, so `ui/mock/*.json` is what the server read from git: regenerate it with `python3 skills/dashboard/tests/make_mock.py` when the state's shape or the fixtures change (a test compares the sample with a fresh read). The logo lives once, in `ui/logo/` (icon and lockup, light and dark): the dashboard serves it as its favicon and sidebar mark, and both READMEs link to the same files. The UI builds HTML as strings: every value from a file goes through `esc` or `md`. It reads `.the-factory/`, the `rex` CLI and git only. By the user's decision it must never add Claude hooks or write factory files. Its only side effect is `rex focus`, and decisions stay typed by the human in the orchestrator session.
- **State lives on disk** under `<home>/.the-factory/`: `PROJECT.md`, `wiki/`, and per topic `spec.md`, `STATE.md`, `LOG.md`, `attempts/`, `work/`, `wt/`. Any session can resume from it. `templates/` holds the initial files (`en/` and `ko/` per language; `STATE.md` has one shared version).
- **The gate and the prompts encode the same rules.** `gate.py` enforces some of them: remote actions need `ask` or are denied, subagents write only under `work/`, read-only roles (`READ_ONLY_ROLES`) write nothing else, only the librarian writes the wiki, a topic branch ships only when `STATE.md` says `approved` and its tree hash matches. The rest are only instructions. The README section "What is enforced, and by what" maps each rule to its mechanism. When you change a rule, update the gate, the skill or agent prompts that describe it, and that table.
- `gate.py` reads `PROJECT.md` as plain `key: value` lines (`setting`) and reads each topic's `STATE.md` (`topic_rows`): the `phase:` line, plus the branch (column 2) and approved tree (column 4) of the `## Repos` table. It finds the repository a remote command runs in from `git -C`, then the `cd` chain before the command, then `cwd` (`target_repo`), and denies a push or pull request when that is not a repository. If you rename keys or reshape these files in `templates/`, keep the gate's parsers in step.
- Registered repositories are found through `.git/info/the-factory-home` (the marker `init` writes), and through a `.the-factory/` folder in a parent directory.

## Conventions

- **Keep `README.md` and `README.ko.md` in sync.** Every user-facing change goes into both.
- **Version bump when behaviour changes, not for documents.** A change to skills, agents, hooks, scripts, templates or the dashboard bumps `version` in `.claude-plugin/plugin.json` (semver). A change to only `README*.md`, `CLAUDE.md`, diagrams or comments does not.
- Adding a command means a new `skills/<name>/SKILL.md`, plus a row in `skills/help/SKILL.md` and in both READMEs.
- Commit messages are in Korean: `[Factory][ENH|BUG|DOC] <summary>`, then a `[Detail]` line saying what was wrong, a bullet list of changes, and the version bump as the last bullet when there is one.
- Prompt prose style: short, declarative and specific ("Do not...", "Only..."). Each rule says what is enforced and by which mechanism. Avoid hedging.
