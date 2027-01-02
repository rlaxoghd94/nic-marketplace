---
name: ship
description: After a human has approved a the-factory topic, shape the commits, push the topic branch of every repository it changed, and optionally open pull requests. Use /the-factory:ship <topic> [pr]. Only a human can start this, and each remote action still asks for confirmation.
argument-hint: "<topic> [pr]"
disable-model-invocation: true
---

Take an approved topic to the remote. Arguments: `$ARGUMENTS` (topic, then optionally `pr`).

Usage: `/the-factory:ship <topic> [pr]`. If the argument is `help`, or the second word is anything other than `pr`, show this line with one example and stop. With no topic: list the topics whose `phase` is `approved` and ask which one; if there are none, say that nothing is approved and stop. Never pick a topic yourself.

The human started this command, which is their request to ship. It is not a second approval of content: you ship exactly the trees they approved, or nothing.

Find the factory home `H`: the nearest ancestor of the current directory that contains `.the-factory/PROJECT.md`; failing that, the path stored in `$(git rev-parse --path-format=absolute --git-common-dir)/info/the-factory-home`. Run every git and `gh` command against a repository's physical path: `git -C <repo> ...`, and `cd <repo> && gh ...`. The gate reads the repository from exactly these two forms and refuses a push or pull request whose repository it cannot tell.

**A topic of the old format.** If `<topic>/STATE.md` has no `format: 2` line, do nothing else first: tell the human the topic has to be converted (`STATE.md` is rewritten, the original stays as `STATE.v1.md`, no other file changes) and ask for their approval. On approval run `python3 "${CLAUDE_PLUGIN_ROOT}/scripts/ledger.py" migrate <H> <topic>`. If they decline, do nothing and stop. If the command fails, report its line and stop.

## 1. Preconditions

Read PROJECT.md and `<topic>/STATE.md`. All of these must hold for every row of the Repos table; if one does not, say which repository and which condition, and stop before touching any of them.

- `phase` is `approved`, and the latest `attempts/<N>.md` reads `decision: approved`.
- The topic branch is checked out and the working tree is clean.
- `git rev-parse HEAD^{tree}` equals that repository's `approved-tree`. If it differs, the code changed after approval: tell the human to run `/the-factory:run <topic>` so it is verified and approved again.

## 2. Shape the commits

For each repository, if `ship-squash` is `yes`: `git reset --soft <base>` and make one commit. This rewrites only local, unpushed history, and the tree stays identical; confirm with `git rev-parse HEAD^{tree}` afterwards and stop if it does not match `approved-tree`.

Draft each commit message in the project `language`, following that repository's convention in PROJECT.md (read the rule file if one is named). Base it on the spec's Goal and the report, describe only what changed in that repository, and state only what the verifier's evidence supports.

If the `prose` slot is resolved, invoke that skill on the drafts. Requirement IDs, paths, commands and numbers must come through unchanged; if any claim changed, keep your draft.

Show all messages to the human together and apply their edits before committing.

## 3. Push

With more than one repository, tell the human the order you will push in (the order of the Repos table) and let them change it; a consumer usually goes after the thing it depends on.

For each repository: `git push -u origin <branch>`. The gate refuses the push unless the branch's tree is the approved one, and otherwise asks the human to confirm each one. A refusal is not something to work around: report it and stop. If they decline one, stop there: later repositories are not pushed, and you report exactly which were pushed and which were not.

Never force-push, never push to a default branch, never push any other branch.

## 4. Pull requests (only when the argument includes `pr`)

One pull request per repository, against its `default-branch`, in push order. Write the body in the project `language`. If the `pr-body` slot is resolved, invoke that skill; otherwise use the repository's PR template if one exists, or: what changed here, why, how it was verified (the AC rows for this repository), what was not verified, and risks. With several repositories, name the sibling branches and say which must merge first. Run the `prose` pass under the same limits as the commit message.

`gh pr create`. The gate asks each time. Do not merge pull requests and do not enable auto-merge.

## 5. Close the topic

Record it. Do not edit `STATE.md` or `events.jsonl`. `LOG.md` belongs to the old format only: do not create it.

```
python3 "${CLAUDE_PLUGIN_ROOT}/scripts/ledger.py" phase <H> <topic> shipped
python3 "${CLAUDE_PLUGIN_ROOT}/scripts/ledger.py" set <H> <topic> next "<each pushed commit and PR URL>"
```

**File it in the wiki.** Unless `memory` in PROJECT.md is `off`, dispatch `the-factory:librarian` in ingest mode before deleting anything, as `${CLAUDE_PLUGIN_ROOT}/skills/run/reference/dispatch.md` describes: the wiki's path, the topic's `spec.md` and every `attempts/` file as sources, and each repository's shipped commit as `As-of`. The earlier reports hold the human's rejections, which is why this runs before the cleanup. `nothing to file` is a normal answer. If it fails, say so and mention `/the-factory:librarian ingest <topic>`; shipping is already done and is not undone.

Then run `python3 "${CLAUDE_PLUGIN_ROOT}/scripts/usage.py" orchestrator <H> <topic>` to count this session, and delete `baseline-*.md`, `work/`, `wt/`, every `attempts/` file except the last, and the `LOG.md` that only a topic converted from the old format has. What remains is `spec.md`, the final report, `usage.jsonl`, `STATE.md`, `events.jsonl` and `runs/`.

Report to the human: per repository, the branch, the commit and the PR URL if any; the wiki pages the librarian changed, if any; then anything from the report's Not verified section that is still open.
