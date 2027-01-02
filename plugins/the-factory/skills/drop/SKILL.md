---
name: drop
description: Give up a the-factory topic without shipping it. Marks it dropped so that it stops showing as working or waiting, closes its panes, and keeps its branches and files. Use /the-factory:drop <topic> [reason]. Only a human can start this.
argument-hint: "<topic> [reason]"
disable-model-invocation: true
---

Give up a topic. Arguments: `$ARGUMENTS` (topic, then optionally why).

Usage: `/the-factory:drop <topic> [reason]`. If the argument is `help`, show this line with one example and stop. With no topic: list the topics whose `phase` is neither `shipped` nor `dropped` and ask which one. Never pick a topic yourself.

The human started this command, which is their decision to stop. Dropping deletes nothing: it changes how the topic is counted.

**A topic of the old format.** If `<topic>/STATE.md` has no `format: 2` line, do nothing else first: tell the human the topic has to be converted (`STATE.md` is rewritten, the original stays as `STATE.v1.md`, no other file changes) and ask for their approval. On approval run `python3 "${CLAUDE_PLUGIN_ROOT}/scripts/ledger.py" migrate <H> <topic>`. If they decline, do nothing and stop. If the command fails, report its line and stop. This comes right after finding `H` in step 1, before its `phase` checks.

1. Find the factory home `H` as `/the-factory:run` does. No `H/.the-factory/<topic>/STATE.md`: say so and stop. `phase: shipped`: say it is shipped and stop. `phase: dropped`: say so and stop.
2. Close the panes on the `panes:` line of `STATE.md`, as `${CLAUDE_PLUGIN_ROOT}/skills/run/reference/panes.md` says under Close, then run `python3 "${CLAUDE_PLUGIN_ROOT}/scripts/ledger.py" set <H> <topic> panes -`. Close no other pane. A pane that no longer exists needs no closing.
3. Note the `phase` the topic is in, then record the drop. `<reason>` is the human's, or `no reason given`. Do not edit `STATE.md` or `events.jsonl`. `LOG.md` belongs to the old format only: do not create it. The Repos and Tasks tables stay as they are: they say how far the work got.

   ```
   python3 "${CLAUDE_PLUGIN_ROOT}/scripts/ledger.py" phase <H> <topic> dropped --reason "<reason>"
   python3 "${CLAUDE_PLUGIN_ROOT}/scripts/ledger.py" set <H> <topic> next "dropped at <the phase it was in>: <reason>"
   ```
4. Run `python3 "${CLAUDE_PLUGIN_ROOT}/scripts/usage.py" orchestrator <H> <topic>` to count this session.

Do not delete branches, worktrees, `work/` or `attempts/`, do not push, and do not file the topic in the wiki: nothing in it was approved.

Report to the human in the project `language`: that the topic is dropped; what still exists, namely each topic branch from the Repos table and each worktree under `wt/`, with the `git` commands that would remove them if they want that; and that `/the-factory:spec <topic>` takes the topic up again.
