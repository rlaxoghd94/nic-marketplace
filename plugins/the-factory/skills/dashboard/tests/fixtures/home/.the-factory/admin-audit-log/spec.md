# Spec: admin-audit-log

status: draft

## Goal

Admins see who changed which setting and when, and can export the list. Entries cannot be edited after they are written.

## Non-goals

- Auditing shopper actions.

## Requirements

### R1 Audit entries

- R1-AC1: every settings change writes one entry — verify (api): `pnpm test audit` -> pass
