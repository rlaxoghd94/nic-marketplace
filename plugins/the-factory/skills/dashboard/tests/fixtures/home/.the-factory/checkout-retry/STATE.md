# STATE: checkout-retry

phase: awaiting-human
scale: M
attempt: 2
fix-round: 1
panes: -
next: wait for the human's decision on attempt 2
updated: 2026-12-14T13:20:05Z

## Repos

| repo | branch | base | approved-tree |
| --- | --- | --- | --- |
| api | factory/checkout-retry | main | - |
| web | factory/checkout-retry | main | - |

## Tasks

| id | repo | reqs | agent | model/effort | owns | after | parallel | status | merged | work |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| t1 | api | R1-AC1, R1-AC2, R1-AC3 | implementer | opus / high | api/src/payments/retry.ts | - | no | done | yes | work/t1-implementer.md |
| t2 | api | R2-AC1, R2-AC2 | implementer | sonnet / medium | api/src/payments/idempotency.ts | t1 | no | done | yes | work/t2-implementer.md |
| t3 | web | R3-AC1, R3-AC2 | implementer | sonnet / medium | web/src/checkout/* | t1 | yes | done | yes | work/t3-implementer.md |
| t4 | api | R4-AC1 | test-writer | sonnet / medium | api/test/payments/* | t1 | yes | done | yes | work/t4-test-writer.md |
