---
name: drop
description: Give up a the-factory topic without shipping it. Marks it dropped so that it stops showing as working or waiting, closes its panes, and keeps its branches and files. Use /the-factory:drop <topic> [reason]. Only a human can start this.
argument-hint: "<topic> [reason]"
disable-model-invocation: true
---

Give up a topic. Arguments: `$ARGUMENTS` (topic, then optionally why).

Usage: `/the-factory:drop <topic> [reason]`. If the argument is `help`, show this line with one example and stop. With no topic: list the topics whose `phase` is neither `shipped` nor `dropped` and ask which one. Never pick a topic yourself.

The human started this command, which is their decision to stop. Dropping deletes nothing: it changes how the topic is counted.

1. Find the factory home `H` as `/the-factory:run` does. No `H/.the-factory/<topic>/STATE.md`: say so and stop. `phase: shipped`: say it is shipped and stop. `phase: dropped`: say so and stop.
2. Close the panes on the `panes:` line of `STATE.md`, as `${CLAUDE_PLUGIN_ROOT}/skills/run/reference/panes.md` says under Close, and set the line to `-`. Close no other pane. A pane that no longer exists is only removed from the line.
3. In `STATE.md` set `phase: dropped`, `next: dropped at <the phase it was in>: <reason, or "no reason given">`, and `updated`. Leave the Repos and Tasks tables as they are: they say how far the work got.
4. Add one line to `LOG.md`: the time, `dropped`, and the same text as `next`.
5. Run `python3 "${CLAUDE_PLUGIN_ROOT}/scripts/usage.py" orchestrator <H> <topic>` to count this session.

Do not delete branches, worktrees, `work/` or `attempts/`, do not push, and do not file the topic in the wiki: nothing in it was approved.

Report to the human in the project `language`: that the topic is dropped; what still exists, namely each topic branch from the Repos table and each worktree under `wt/`, with the `git` commands that would remove them if they want that; and that `/the-factory:spec <topic>` takes the topic up again.
