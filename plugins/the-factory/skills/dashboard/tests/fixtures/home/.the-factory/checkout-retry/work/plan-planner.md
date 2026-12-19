STATUS: DONE
risk-review: yes — payment flow and a new environment variable
## Tasks
| id | repo | reqs | agent | model/effort | owns | after | parallel | status | merged | work |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| t1 | api | R1-AC1, R1-AC2, R1-AC3 | implementer | opus / high | api/src/payments/retry.ts | - | no | todo | - | - |
## Briefs
### t1 Retry endpoint for a failed payment
Goal: Add `POST /payments/:id/retry` with the 3-retry limit and the 409 answer.
Done when: R1-AC1 to R1-AC3 pass; `pnpm test retry`.
### t2 Charge once however often the shopper retries
Goal: Store an idempotency key per payment so that repeated retries charge once.
Done when: R2-AC1 and R2-AC2 pass; `pnpm test idempotency`.
### t3 Retry button on the checkout page
Goal: Show the failure reason and a retry button, disabled while a retry runs.
Done when: R3-AC1 and R3-AC2 pass; `pnpm test checkout`.
### t4 API tests for the retry limit
Goal: Write the payment tests from the spec.
Done when: R4-AC1 passes; `pnpm test payments`.
## Contracts
### t1 <-> t3
`POST /payments/:id/retry` answers `{ status, attemptsLeft }`.
