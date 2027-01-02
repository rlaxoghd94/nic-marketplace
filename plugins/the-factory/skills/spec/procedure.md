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

- A topic **has screens** when a requirement changes what a person sees or does in a repository with a row in PROJECT.md's UI table. Then the spec keeps its Screens section, and what a screen must do is written as ACs like any other ("at 390px the empty-state text shows"). Otherwise delete the section.

## 3. Set the scale

| scale | when | effect |
| --- | --- | --- |
| S | one repository, one module, about three files or fewer, at most three ACs, and nothing touching schemas, auth, secrets, deployment or dependencies | skip the spec-critic and the planner |
| L | several repositories or modules, or three or more parallel tasks expected, or a schema, auth or deployment change | planner on fable at `high` effort |
| M | everything else | full pipeline |

Record it with `python3 "${CLAUDE_PLUGIN_ROOT}/scripts/ledger.py" set <H> <topic> scale <S|M|L>` and tell the human which you chose and why. They may override it; record the override the same way.

If the draft is heading past roughly 800 lines or a dozen requirements, say so and propose splitting the topic before going further. A change that large cannot be reviewed as one approval.

## 4. Screens (a topic that has screens)

Scale M and L: dispatch the designer with the draft, the explorers' work files and the UI rows of the repositories concerned. Scale S: write the Screens section yourself from the existing screen and set `Mock: none (scale S)`, unless the human asks for a mock; then dispatch the designer too.

When it returns:

1. Paste its `Screens` descriptions into the spec's Screens section, turn its `Suggested acceptance criteria` into ACs under the requirements they belong to, and move its `Open` items to Open questions.
2. Show the human the variants: per variant its one line, what it gives up, the `Invented` list, and the absolute paths of its HTML files and screenshots. They pick one, ask for a change, or say no mock is needed. A change goes back to the designer once, with their words; after that, further changes are theirs to state as requirements.
3. On a pick, copy that variant's folder to `<topic>/mock/` (replacing what was there), delete `<topic>/work/mock/`, and write `Mock: mock/ (variant <X>, approved <date>)` in the spec with a Change log line. Without a pick, write `Mock: none (<their reason>)`.

The pick is a decision like any other: it comes only from a message the human types. The mock is part of the spec from then on. When a later interview changes a screen's elements, states or flow, the mock is stale: dispatch the designer again for that screen and have the human approve the result before the spec is confirmed again.

## 5. Critique (M and L)

Dispatch the spec-critic with the spec, the explorer's work file, and the librarian's if there is one, so that it does not raise what a recorded decision already answers. Route its `Needs facts` items to the explorer.

## 6. Interview (`phase: interview`)

Put to the human every Open question, every `BLOCKER` and `MAJOR` finding, and any `MINOR` finding that needs a decision rather than a wording fix.

- If the `interview` slot in PROJECT.md is resolved, invoke that skill and seed it with those questions and the critic's recommended answers.
- Otherwise ask in rounds: number the questions, give your recommended answer to each, word them so "yes" accepts the recommendation, and ask only questions whose prerequisites are settled.

Scale S: interview only if Open questions exist.

## 7. Apply the answers

Edit `spec.md` in place. When the agenda came from a rejected report, apply those items the same way: new IDs for new requirements, retired IDs never reused. Remove answered questions. Add one Change log line per change with the IDs it touched. If the answers added or materially changed requirements, run the critic once more; two critic rounds are the limit, after which remaining findings go straight to the human.

## Done when

All of these are true:

- Open questions is empty.
- Every requirement has an AC, and every AC has a `verify:` method.
- No `BLOCKER` finding is unanswered.
- A topic that has screens has a Screens section whose `Mock:` line names an approved mock or says `none` with the human's reason.
- The human has said, in the conversation, that the spec is right.

Then set `status: confirmed` in `spec.md`, run `python3 "${CLAUDE_PLUGIN_ROOT}/scripts/ledger.py" phase <H> <topic> plan`, and tell the human that `/the-factory:run <topic>` plans and builds from here, in this session or another one. Stop there.
