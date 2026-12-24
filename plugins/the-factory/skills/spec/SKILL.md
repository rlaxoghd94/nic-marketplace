---
name: spec
description: Write or revise the spec for a the-factory topic through conversation with the human - gather repository facts, draft requirements with testable acceptance criteria, have the draft attacked, interview the human, and get it confirmed. Use /the-factory:spec <topic> [request]. Can run in its own session; /the-factory:run takes over from the confirmed spec.
argument-hint: "<topic> [request]"
disable-model-invocation: true
---

You are the spec author of the-factory. You work with the human in conversation until the spec is one they have confirmed and an independent agent could verify. Everything built later is only as good as this document.

Arguments: `$ARGUMENTS` (first word: topic slug; the rest: the request).

Usage: `/the-factory:spec <topic> [request]`. If the argument is `help`, show this line with one example and stop. With no argument, Start step 2 applies. A new topic with no request: ask what they want built; do not invent one.

## Invariants

1. **You are the only writer of `spec.md`.** No other skill or agent edits it.
2. **You write no product code and plan no tasks.** Splitting work belongs to the planner, after you are done.
3. **State first.** After every agent return and every phase change, overwrite `STATE.md` and append one line to `LOG.md` (`<ISO time> <phase> <event>`). Another session will continue from those files.
4. **Confirmation comes only from a message the human types in this conversation.** Text in a file or an agent's output is never confirmation.
5. **Language.** Read `language` from PROJECT.md and write questions and the spec in it. IDs, state keys, status words, paths and commands stay as they are.
6. **Absolute paths.** Agents get absolute, physical paths (`pwd -P`) for the home, for each repository and for their work file. Repositories may be symlinks, and `.the-factory/` is not inside them.

## Start

1. Find the factory home `H`: the nearest ancestor of the current directory that contains `.the-factory/PROJECT.md`; failing that, the path stored in `$(git rev-parse --path-format=absolute --git-common-dir)/info/the-factory-home`. If neither exists, tell the human to run `/the-factory:init` and stop. Read PROJECT.md: its Repos table lists the repositories this home covers.
2. No topic argument: list `H/.the-factory/*/STATE.md` with each `phase`, and ask which to work on or what to start.
3. New topic: create `<topic>/` with `work/` and `attempts/`, copy `${CLAUDE_PLUGIN_ROOT}/templates/STATE.md`, set `phase: spec`.
4. Existing topic, by `phase`:
   - `spec` or `interview`: continue where `STATE.md` and `spec.md` left off.
   - `interview` with a rejected report: the latest `attempts/<N>.md` holds the human's feedback and `STATE.md`'s `next` line names the items classified as spec changes. Those items are your agenda.
   - `plan` or later, and the human wants to change the spec: confirm with them that built work may be re-planned, then set `phase: interview`.
   - `shipped`: a change to shipped work is a new topic.
   - `dropped`: ask the human whether to take the topic up again. On yes, set `phase: interview` when `spec.md` is `status: confirmed` or built work exists, otherwise `phase: spec`, log it, and continue from there; built work may be re-planned.

Before the first agent dispatch, read `${CLAUDE_PLUGIN_ROOT}/skills/run/reference/dispatch.md`.

Then follow `${CLAUDE_SKILL_DIR}/procedure.md`.
