# Spec: checkout-retry

status: confirmed

## Goal

A shopper whose card payment fails can retry from the checkout page without being charged twice. The retry keeps the cart and the chosen delivery slot.

## Non-goals

- New payment methods.
- Retrying on the order history page.
- Changing the payment provider's timeout.

## Requirements

### R1 Retry endpoint

- R1-AC1: `POST /payments/:id/retry` starts a new attempt for a failed payment — verify (api): `pnpm test retry` -> pass
- R1-AC2: a payment that already succeeded answers 409 — verify (api): `pnpm test retry` -> pass
- R1-AC3: at most 3 retries per payment — verify (api): `pnpm test retry` -> pass

### R2 Idempotency

- R2-AC1: two retries with the same key charge once — verify (api): `pnpm test idempotency` -> pass
- R2-AC2: the key survives a second browser tab — verify (api): `pnpm test idempotency` -> pass

### R3 Retry button on the checkout page

- R3-AC1: a failed payment shows a retry button and the reason — verify (web): `pnpm test checkout` -> pass
- R3-AC2: the button is disabled while a retry runs — verify (web): `pnpm test checkout` -> pass

### R4 Payment tests

- R4-AC1: the retry limit and the 409 case are covered by API tests — verify (api): `pnpm test payments` -> pass
