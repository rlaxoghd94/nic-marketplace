# Phases: report and human decision

Goal of these phases: the human decides on evidence they can check, and the decision is recorded against the exact content they saw.

## 1. Write the report (`phase: report`)

Copy `${CLAUDE_PLUGIN_ROOT}/templates/<language>/attempt.md` to `<topic>/attempts/<attempt>.md` and fill it:

- Header: one row per repository in `STATE.md`'s Repos table, with `base`, and `head` and `tree` of the topic branch from `git -C <repo> rev-parse <branch> <branch>^{tree}` (the branch, not `HEAD`: the repository's path may have another branch checked out). On the `change:` line, per repository, the files and lines from `git -C <repo> diff --shortstat <base>..HEAD`.
- Acceptance criteria: the verifier's table, copied without edits. You do not upgrade, merge or summarise verdicts.
- Not verified: every `UNVERIFIED` item with how the human can check it. Checks the verifier marked `pre-existing` are listed here too, as failing before this change.
- Risks: the risk-reviewer's findings and human-only checks, or "not triggered".
- UI review: the ui-reviewer's Checks table, copied without edits; under it its Findings one line each, its `Pre-existing` lines, and its `Looks` lines marked as not verdicts. "not triggered" when no ui-reviewer ran, and then the section has no table. An `UNVERIFIED` check also goes under Not verified.
- Where to look first: at most five locations, ordered by how much damage a mistake there would do. Draw on the risk findings, the verifier's `Consider:` notes, the implementers' Assumptions, the simplifier's Suspected bugs, and any FAIL that was fixed in a fix round.
- Assumptions and deviations: from the implementers' and test-writers' work files.
- Review notes: the verifier's `Notes`, copied without edits, or "none". They are what it saw by reading, not verdicts: you open no fix task for one and you do not drop one.
- Time and cost: run `python3 "${CLAUDE_PLUGIN_ROOT}/scripts/usage.py" orchestrator <H> <topic>`, then `python3 "${CLAUDE_PLUGIN_ROOT}/scripts/usage.py" summary <H> <topic>`, and paste its lines as they are.
- Summary: last, after everything above is filled. If anything failed or is unverified, the first sentence says so. If the lines added and deleted across all repositories exceed `large-change-lines` in PROJECT.md (1000 when the key is absent), the next sentence gives the total and says the change is larger than one review usually holds, so that the human can read it one repository or one task commit at a time.

Then run the gate:

```sh
python3 "${CLAUDE_PLUGIN_ROOT}/scripts/check.py" <H> <topic> report
```

It exits 0 only when the report's Acceptance criteria table equals the verifier's row for row, the UI review table equals the ui-reviewer's when one ran, and the header's `head` and `tree` are each repository's current ones. Each printed line names one difference. Fix the report from the verifier's file and run it again until it prints `ok`. Never edit the verifier's file.

## 2. Prose pass

If the `prose` slot is resolved, invoke that skill on the Summary, Where to look first, and Assumptions sections only. Tables, IDs, verdicts, commands, numbers and paths are off limits. Afterwards compare with your draft: if any claim, number or verdict changed, throw the pass away and keep the draft. Run the `report` gate again; if it fails, the pass touched what it must not: keep the draft.

## 3. Ask for the decision (`phase: awaiting-human`)

Tell the human, briefly: the result in one or two sentences, the count of PASS, FAIL and UNVERIFIED, the report's path, and that `git diff <base>..HEAD` on the topic branch of each listed repository is the change. Ask them to approve, or to say what is wrong.

Run `python3 "${CLAUDE_PLUGIN_ROOT}/scripts/ledger.py" phase <H> <topic> awaiting-human` and end your turn. Do not continue with anything else on this topic until they answer.

## 4. Record the decision

**Approved** (the human said so in the conversation):

1. In the report: `decision: approved`, `approved-trees: <repo>=<tree>, ...`. Then, for each repository, `python3 "${CLAUDE_PLUGIN_ROOT}/scripts/ledger.py" repo <H> <topic> <repo name> --approved-tree <tree>`, and after the last one `python3 "${CLAUDE_PLUGIN_ROOT}/scripts/ledger.py" phase <H> <topic> approved`. Approval covers all listed repositories together or none.
2. Delete the contents of `work/` and remove any leftover task worktrees under `wt/`.
3. Tell them `/the-factory:ship <topic>` commits and pushes, and `/the-factory:ship <topic> pr` also opens a pull request. Stop.

Before you record an approval, run the `report` gate again. If it fails, something changed after the report: tell the human what it printed, and verify again before recording anything.

**Not approved:**

1. In the report: `decision: rejected`, and their feedback verbatim under `feedback`.
2. Classify each item, and show the human your classification in one short list:
   - `SPEC`: a requirement is wrong, missing or has changed. This includes a preference the spec never stated; it becomes a Constraint or a requirement.
   - `IMPL`: the spec is right and the code does not meet it.
3. Ask only about items you cannot classify.
4. Delete the contents of `work/` and remove any leftover task worktrees under `wt/` (`git -C <repo> worktree remove`). Run `python3 "${CLAUDE_PLUGIN_ROOT}/scripts/ledger.py" set <H> <topic> attempt <the next number>` and `python3 "${CLAUDE_PLUGIN_ROOT}/scripts/ledger.py" set <H> <topic> fix-round 0`. If `attempt` now exceeds `max-attempts`, stop and ask the human whether to continue, narrow the topic, or split it.
5. Any `SPEC` item: you do not edit the spec. Run `python3 "${CLAUDE_PLUGIN_ROOT}/scripts/ledger.py" phase <H> <topic> interview --reason "SPEC items in the feedback"` and `python3 "${CLAUDE_PLUGIN_ROOT}/scripts/ledger.py" set <H> <topic> next "<the SPEC items>"`, tell the human to run `/the-factory:spec <topic>`, and stop. `IMPL` items from the same feedback wait in the report; after the spec is confirmed again the planner re-plans with both.
6. `IMPL` items only: create the fix tasks directly, each with `python3 "${CLAUDE_PLUGIN_ROOT}/scripts/ledger.py" task <H> <topic> <id> --repo <repo name> --reqs <AC ids> --role <implementer|test-writer> --model <model/effort> --owns "<paths>" --title "<one line saying what is wrong>" --origin <the cards whose work failed>`, then run `python3 "${CLAUDE_PLUGIN_ROOT}/scripts/ledger.py" phase <H> <topic> build`.

## Done when

The report holds a decision the human stated, `STATE.md` matches it, and `work/` is empty.
