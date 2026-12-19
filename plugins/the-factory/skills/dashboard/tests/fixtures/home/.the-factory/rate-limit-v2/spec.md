# Spec: rate-limit-v2

status: confirmed

## Goal

API keys are limited by a sliding window instead of a fixed minute, so a burst at the minute boundary no longer doubles the allowance.

## Non-goals

- Per-endpoint limits.

## Requirements

### R1 Sliding window

- R1-AC1: 100 requests in any 60 seconds pass, the 101st answers 429 — verify (api): `pnpm test limits` -> pass
- R1-AC2: the window slides per API key — verify (api): `pnpm test limits` -> pass
- R1-AC3: a burst across a minute boundary is limited — verify (api): `pnpm test limits` -> pass

### R2 Headers

- R2-AC1: a 429 answer carries `Retry-After` — verify (api): `pnpm test headers` -> pass
