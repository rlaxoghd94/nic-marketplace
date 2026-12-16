# Phases: report and human decision

Goal of these phases: the human decides on evidence they can check, and the decision is recorded against the exact content they saw.

## 1. Write the report (`phase: report`)

Copy `${CLAUDE_PLUGIN_ROOT}/templates/<language>/attempt.md` to `<topic>/attempts/<attempt>.md` and fill it:

- Header: one row per repository in `STATE.md`'s Repos table, with `base`, `head`, and `tree` from `git -C <repo> rev-parse HEAD^{tree}`. On the `change:` line, per repository, the files and lines from `git -C <repo> diff --shortstat <base>..HEAD`.
- Acceptance criteria: the verifier's table, copied without edits. You do not upgrade, merge or summarise verdicts.
- Not verified: every `UNVERIFIED` item with how the human can check it. Checks the verifier marked `pre-existing` are listed here too, as failing before this change.
- Risks: the risk-reviewer's findings and human-only checks, or "not triggered".
- Where to look first: at most five locations, ordered by how much damage a mistake there would do. Draw on the risk findings, the verifier's `Consider:` notes, the implementers' Assumptions, the simplifier's Suspected bugs, and any FAIL that was fixed in a fix round.
- Assumptions and deviations: from the implementers' and test-writers' work files.
- Review notes: the verifier's `Notes`, copied without edits, or "none". They are what it saw by reading, not verdicts: you open no fix task for one and you do not drop one.
- Summary: last, after everything above is filled. If anything failed or is unverified, the first sentence says so. If the lines added and deleted across all repositories exceed `large-change-lines` in PROJECT.md (1000 when the key is absent), the next sentence gives the total and says the change is larger than one review usually holds, so that the human can read it one repository or one task commit at a time.

## 2. Prose pass

If the `prose` slot is resolved, invoke that skill on the Summary, Where to look first, and Assumptions sections only. Tables, IDs, verdicts, commands, numbers and paths are off limits. Afterwards compare with your draft: if any claim, number or verdict changed, throw the pass away and keep the draft.

## 3. Ask for the decision (`phase: awaiting-human`)

Tell the human, briefly: the result in one or two sentences, the count of PASS, FAIL and UNVERIFIED, the report's path, and that `git diff <base>..HEAD` on the topic branch of each listed repository is the change. Ask them to approve, or to say what is wrong.

Set `phase: awaiting-human` and end your turn. Do not continue with anything else on this topic until they answer.

## 4. Record the decision

**Approved** (the human said so in the conversation):

1. In the report: `decision: approved`, `approved-trees: <repo>=<tree>, ...`. In `STATE.md`: each repository's `approved-tree`, and `phase: approved`. Approval covers all listed repositories together or none.
2. Delete the contents of `work/` and remove any leftover task worktrees under `wt/`.
3. Tell them `/the-factory:ship <topic>` commits and pushes, and `/the-factory:ship <topic> pr` also opens a pull request. Stop.

If any repository's HEAD tree no longer equals its reported `tree` when they approve, something changed after the report. Say so and verify again before recording anything.

**Not approved:**

1. In the report: `decision: rejected`, and their feedback verbatim under `feedback`.
2. Classify each item, and show the human your classification in one short list:
   - `SPEC`: a requirement is wrong, missing or has changed. This includes a preference the spec never stated; it becomes a Constraint or a requirement.
   - `IMPL`: the spec is right and the code does not meet it.
3. Ask only about items you cannot classify.
4. Delete the contents of `work/` and remove any leftover task worktrees under `wt/` (`git -C <repo> worktree remove`). Increment `attempt`, reset `fix-round` to 0. If `attempt` now exceeds `max-attempts`, stop and ask the human whether to continue, narrow the topic, or split it.
5. Any `SPEC` item: you do not edit the spec. Set `phase: interview`, name the `SPEC` items in `STATE.md`'s `next` line, tell the human to run `/the-factory:spec <topic>`, and stop. `IMPL` items from the same feedback wait in the report; after the spec is confirmed again the planner re-plans with both.
6. `IMPL` items only: create fix tasks directly and set `phase: build`.

## Done when

The report holds a decision the human stated, `STATE.md` matches it, and `work/` is empty.
