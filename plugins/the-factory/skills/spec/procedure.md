# Procedure: spec and interview

Goal: a `spec.md` the human has confirmed, in which every requirement can be checked by running something.

## 1. Gather facts (`phase: spec`)

Write down the questions about the repository that the request raises: where the affected code lives, what already exists, which conventions apply.

**Recall first.** If `memory` in PROJECT.md is not `off` and the wiki (PROJECT.md's `wiki:` line, relative to the home) has an `index.md`, dispatch the librarian in query mode with the request and those questions, and wait for it. Its `Decisions` are what the human already settled: write them into the draft as Constraints with the page they came from, and do not ask about them again unless the request contradicts one. Its `Leads` are a cache of the code: pass them to the explorer as `Leads to confirm`, and drop a question only when a lead answers it and the explorer confirms the lead. With no wiki yet, skip this.

Then dispatch the explorer in scout mode with those questions; with several repositories, one explorer per repository the request touches, in one message. Do not ask the human for anything the repository can answer.

Every dispatch in this procedure follows `${CLAUDE_PLUGIN_ROOT}/skills/run/reference/dispatch.md`, recording of time and cost included. Once the topic folder exists, run `python3 "${CLAUDE_PLUGIN_ROOT}/scripts/usage.py" orchestrator <H> <topic>` to open this session's window, and again when the spec is confirmed.

## 2. Draft the spec

Copy `${CLAUDE_PLUGIN_ROOT}/templates/<language>/spec.md` to `<topic>/spec.md` and fill it from the request, the conversation and the explorer's facts.

- Every requirement gets an ID (`R1`) and at least one acceptance criterion (`R1-AC1`).
- Every AC states an observable result and a `verify:` method that can be executed: a command and its expected output, a test to be written, a request and its response.
- With several repositories, write `verify (<repo>):` so it is clear where the check runs, and say in each requirement which repositories it changes. A requirement may span repositories; an interface between them is a requirement of its own, with ACs on both sides.
- Put anything you had to assume under Open questions instead of deciding it yourself.
- IDs are permanent. When a requirement is removed, its ID is retired, not reused.

## 3. Set the scale

| scale | when | effect |
| --- | --- | --- |
| S | one repository, one module, about three files or fewer, at most three ACs, and nothing touching schemas, auth, secrets, deployment or dependencies | skip the spec-critic and the planner |
| L | several repositories or modules, or three or more parallel tasks expected, or a schema, auth or deployment change | planner on fable at `high` effort |
| M | everything else | full pipeline |

Record `scale` in `STATE.md` and tell the human which you chose and why. They may override it.

If the draft is heading past roughly 800 lines or a dozen requirements, say so and propose splitting the topic before going further. A change that large cannot be reviewed as one approval.

## 4. Critique (M and L)

Dispatch the spec-critic with the spec, the explorer's work file, and the librarian's if there is one, so that it does not raise what a recorded decision already answers. Route its `Needs facts` items to the explorer.

## 5. Interview (`phase: interview`)

Put to the human every Open question, every `BLOCKER` and `MAJOR` finding, and any `MINOR` finding that needs a decision rather than a wording fix.

- If the `interview` slot in PROJECT.md is resolved, invoke that skill and seed it with those questions and the critic's recommended answers.
- Otherwise ask in rounds: number the questions, give your recommended answer to each, word them so "yes" accepts the recommendation, and ask only questions whose prerequisites are settled.

Scale S: interview only if Open questions exist.

## 6. Apply the answers

Edit `spec.md` in place. When the agenda came from a rejected report, apply those items the same way: new IDs for new requirements, retired IDs never reused. Remove answered questions. Add one Change log line per change with the IDs it touched. If the answers added or materially changed requirements, run the critic once more; two critic rounds are the limit, after which remaining findings go straight to the human.

## Done when

All of these are true:

- Open questions is empty.
- Every requirement has an AC, and every AC has a `verify:` method.
- No `BLOCKER` finding is unanswered.
- The human has said, in the conversation, that the spec is right.

Then set `status: confirmed` in `spec.md` and `phase: plan` in `STATE.md`, and tell the human that `/the-factory:run <topic>` plans and builds from here, in this session or another one. Stop there.
