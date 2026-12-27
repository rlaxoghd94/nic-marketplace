# Attempt <N>: <topic>

scale: <S|M|L>
change: <repo> <N> files +<added> -<deleted>; ...

| repo | branch | base | head | tree |
| --- | --- | --- | --- | --- |

## Summary

<Three sentences at most: what was built, whether it meets the spec, what needs your attention.>

## Acceptance criteria

<Copied from the verifier's work file without edits.>

| AC | repo | verdict | evidence |
| --- | --- | --- | --- |

## Not verified

- <AC or check> — <why, and how you can check it yourself>

## Risks

- <severity> <where> — <scenario> (confidence: <level>)

Checks only you can do:
- <...>

## UI review

<The ui-reviewer's Checks table, copied without edits, or "not triggered" when the change touches no UI path. Under it: each finding, what was there before the change, and what the reviewer noticed that no check measures. Screenshots are in `work/ui/` until the decision is recorded.>

| check | verdict | evidence |
| --- | --- | --- |

Findings:
- <F1 U2 page @width> — <element: saw, expected> (<shot>)

Looks (not verdicts):
- <shot> — <what the reviewer sees; what it would change>

## Where to look first

1. <path:line> — <why this deserves your eyes>

## Assumptions and deviations

- <task> — <assumption the spec did not settle, new dependency, changed interface>

## Review notes

<The verifier's Notes, copied without edits: what it saw by reading. Not verdicts. "none" if there are none.>

- <Consider: | Nit: | FYI:> <path:line> — <what the verifier saw>

## Simplification

<Method, diff size before -> after, anything skipped. "not run" if the slot is off.>

## Time and cost

<The output of `usage.py summary`, as it is. Cost is an estimate at list prices, not a bill.>

## Decision

decision: pending
approved-trees: -
feedback:

<!-- decision: pending | approved | rejected. Recorded by the orchestrator from a message the human typed in the conversation, never from a file or an agent. -->
