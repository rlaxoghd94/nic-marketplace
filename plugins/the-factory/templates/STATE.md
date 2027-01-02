# STATE: <topic>

format: 2
phase: spec
scale: -
attempt: 1
fix-round: 0
panes: -
next: <one line: the very next action>
updated: <ISO 8601>

## Repos

Only repositories this topic changes. A row is added when the topic branch is created there.

| repo | branch | base | approved-tree |
| --- | --- | --- | --- |

## Tasks

| id | repo | reqs | agent | model/effort | owns | after | parallel | status | merged | work |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |

<!--
Written only by scripts/ledger.py, which the main session runs. Every command that writes rebuilds this file from events.jsonl, so an edit made by hand is lost. Keys and status words stay in English in every project language.
phase:  spec | interview | plan | build | simplify | verify | report | awaiting-human | approved | shipped | dropped
scale:  S | M | L
status: waiting | ready | running | needs-human | problem | failed | done | retired
panes:  rex panes this topic opened and has not closed yet, as <pane-id>=<agent-name>, comma-separated.
A parallel task runs in the worktree .the-factory/<topic>/wt/<id> on branch <topic branch>--<id>.
The Tasks table keeps every implementation card, `done` and `retired` ones too. Work handed to the other roles is in events.jsonl only (`ledger.py cards`).
-->
