# Project profile

language: en
mode: <single | workspace>
tracked-in-git: no
branch-prefix: factory/

## Repos

One row per repository the factory may change. `path` is relative to this folder's parent (the factory home); a symlink is fine. `UNKNOWN` means nobody has confirmed the command yet; agents skip it and report that.

| repo | path | default-branch | format | lint | test | build | test-paths |
| --- | --- | --- | --- | --- | --- | --- | --- |
| <name> | <.> | <main> | UNKNOWN | UNKNOWN | UNKNOWN | UNKNOWN | <globs> |

## Conventions

Per repository: the commit message convention seen in `git log` (or a rule file path), and instruction files such as `AGENTS.md`, `CLAUDE.md`, `CONTRIBUTING.md`.

- <repo>: <commit convention>; <instruction files>

## UI

One row per repository that has screens; leave the table empty when none has. A change under `ui-paths` (globs, comma-separated) calls the ui-reviewer. `serve` starts the app locally and `url` is where it then answers. `pages` are the paths it opens and `widths` the viewport widths, both comma-separated. The repository needs Playwright installed (`playwright` or `@playwright/test`); without it the screen checks are reported as not verified.

| repo | ui-paths | serve | url | pages | widths |
| --- | --- | --- | --- | --- | --- |

## Integrations

`skill` is matched against installed skill names (the part after the last `:`). Set it to `off` to disable a slot; put any other skill name to swap the tool.

| slot | used for | skill | status |
| --- | --- | --- | --- |
| interview | questioning the human about the spec | grilling | <resolved: name / missing> |
| simplify | reducing the merged diff | ponytail-review | <resolved: name / missing> |
| design | mocks, and tasks that build a screen | impeccable | <resolved: name / missing> |
| prose | reports, commit messages, PR bodies | humanizer | <resolved: name / missing> |
| pr-body | pull request description | pr | <resolved: name / missing> |

## Memory

wiki: .the-factory/wiki
memory: on

`wiki` is the folder the librarian keeps, relative to this home, or an absolute path such as an existing Obsidian vault. `memory: off` stops the automatic recall in `spec` and filing in `ship`; `/the-factory:librarian` still works.

## Limits

max-attempts: 5
max-fix-rounds: 2
ship-squash: yes
panes: auto
pane-timeout-minutes: 30
large-change-lines: 1000
topic-budget-usd: -

`large-change-lines` is the total of added and deleted lines above which a report says the change is larger than one review usually holds.

`topic-budget-usd` is what one topic may cost, in dollars, such as `10`. The dashboard shows each topic against it and marks 80 percent and over. It warns and stops nothing; `-` means no budget.

`panes: auto` runs each agent in its own rex pane when the session is inside rex; `off` always uses in-process subagents.
