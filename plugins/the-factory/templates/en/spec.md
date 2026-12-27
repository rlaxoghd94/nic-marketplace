# Spec: <topic>

status: draft

## Goal

<What changes for whom, in two or three sentences.>

## Non-goals

- <What this topic deliberately does not do.>

## Constraints

<Rules every task must respect: compatibility, conventions, performance budgets, things not to touch. Every implementer receives this section.>

## Requirements

### R1 <title>

<What must be true.>

- R1-AC1: <observable result> — verify (<repo>): `<command or check>` -> <expected>

## Screens

<Only when this topic changes what a person sees; delete the section otherwise. The description comes from the designer; the mock is the variant the human picked. The ui-reviewer compares the built screens with both.>

Mock: <mock/ (variant, date approved) | none (why)>

### S1 <name> — <repo> <address> (<requirement IDs>)

- Elements: <name> (<region>), ...
- States: empty: <what shows> (reach: <address, action, or the request that fails or returns nothing>); loading: <...>; error: <...>; no permission: <...>
- Flow: <where one arrives from; where each action leads>

## Open questions

- <Removed as they are answered. The spec cannot be confirmed while any remain.>

## Change log

- <date> <interview | critic | human-feedback>: <what changed> (<IDs>)

<!-- `verify (<repo>)` names the repository the check runs in; omit it when there is only one.
IDs are permanent: never renumber, never reuse a deleted ID. `status` is draft | confirmed.
`Mock:` is a path inside the topic folder, or `none`; keep the key as written. What a screen must do is still an AC under its requirement. -->
