# Running agents in herdr panes

When the session runs inside herdr, each agent gets its own pane: a real Claude Code session the human can watch, started with the agent's definition, given its brief, and closed when its work is recorded. The roles, the briefs and the rules about what each agent may see are exactly those of `dispatch.md`. Only the way an agent is started and awaited changes.

## When

Use panes when both hold; otherwise use the Agent tool as `dispatch.md` describes.

- `test "${HERDR_ENV:-}" = 1` succeeds. This is true only in a terminal pane managed by herdr, so it is false in the desktop app and in a plain terminal.
- `panes` in PROJECT.md is not `off`.

Never control herdr from outside it, and never fall back to panes for one agent and the Agent tool for the next within a wave.

## Syntax

The installed `herdr` binary and its own skill are the authority for command syntax. If a skill named `herdr` is available in this session, invoke it before the first pane of a session; otherwise read `herdr --skill`. Follow its rules on IDs, focus and safety. This file adds only what the-factory needs on top.

## One agent, step by step

1. **Brief file.** Write the brief to `H/.the-factory/<topic>/work/<id>-<role>.brief.md`. The agent reads it from there, which keeps long briefs out of the terminal and leaves a record of what the agent was told.

2. **Pane.** Split your own pane, keep the human's focus where it is, and start in the agent's `Work dir`:
   `herdr pane split --current --direction <right|down> --cwd <Work dir> --no-focus`
   Choose the direction by the herdr skill's layout rule. Read the pane ID from the JSON response.

3. **Start.** `herdr agent start <name> --kind claude --pane <pane-id> -- --agent the-factory:<role>`
   - `<name>` is `<id>-<role>` in lower case (`t3-implementer`, `v1-verifier`), at most 32 characters. If the name is taken by a live agent, append `-2`.
   - Add `--model <model>` after `--` only when the task row or the roster overrides the agent's default model. An effort override cannot be passed this way; when a row asks for one, note in `LOG.md` that it ran at the agent's default effort.

4. **Record before prompting.** Add `<pane-id>=<name>` to the `panes:` line of `STATE.md` and set the task to `running`. A pane that is not in `STATE.md` cannot be cleaned up after a crash.

5. **Prompt.** `herdr agent prompt <name> "Read your brief at <absolute path of the brief file> and carry it out. When your work file is written, reply with its STATUS line and stop."`
   For a single agent add `--wait --timeout <ms>`. For a wave, prompt every agent first, then run `herdr agent wait <name> --timeout <ms>` for each. The timeout is `pane-timeout-minutes` from PROJECT.md.

6. **Read the outcome.** The work file is the result; the pane's state only tells you when to look.

   | What you see | What it means | What you do |
   | --- | --- | --- |
   | settled (`idle` or `done`) and the work file exists | finished | handle the return as in `dispatch.md` |
   | `blocked` | the agent's session is showing a permission or question dialog | do not answer it; read it with `herdr agent read <name>`, tell the human which pane is waiting and for what, then wait again |
   | settled with no work file, a timeout, or a stalled prompt | it did not finish | read the pane (`--source recent-unwrapped --lines 120`); do not resubmit the same prompt blindly; treat as `PARTIAL` under `dispatch.md`'s Returns, sending the sharper instruction to the same pane |

7. **Close.** Once the outcome is in `STATE.md` (and, for an agent that commits, its commits show in `git -C <Work dir> log`), close the pane: `herdr pane close <pane-id>`. Closing the pane ends the agent. Remove the entry from `panes:`.
   If the agent ended without a work file and you could not tell why, leave the pane open, say so to the human, and keep the entry.

## Rules

- Close only panes listed in your own `panes:` line. Never close a pane, tab or workspace you did not create.
- At most four agent panes open at once. Run a larger wave in batches of four, in task-ID order.
- Do not create tabs, workspaces or herdr worktrees for agents. Task worktrees are plain git worktrees, as in `build.md`.
- A pane agent is a full Claude Code session under the human's own settings. the-factory passes it no permission flags, so it may stop to ask for approval; that is the `blocked` row above. The human answers in that pane.
- A pane agent can be seen and typed into by the human. What the human tells it there is their business, but it is not part of your brief and you do not rely on it; the work file is still the only result.
- The verifier is started with nothing but its brief, in a pane like any other. Do not paste anything into its pane afterwards.

## Resume

For each entry in `panes:` at the start of a session: `herdr agent get <name>`.

- Still working: wait for it as in step 5.
- Settled: read the outcome as in step 6, then close.
- No such agent or pane: drop the entry; the task table and the work files decide the task's status.
