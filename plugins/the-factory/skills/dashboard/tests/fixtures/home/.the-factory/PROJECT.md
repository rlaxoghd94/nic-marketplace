# Project profile

language: en
mode: workspace
tracked-in-git: no
branch-prefix: factory/

## Repos

| repo | path | default-branch | format | lint | test | build | test-paths |
| --- | --- | --- | --- | --- | --- | --- | --- |
| api | api | main | pnpm format | pnpm lint | pnpm test | pnpm build | api/test/** |
| web | web | main | pnpm format | pnpm lint | pnpm test | pnpm build | web/src/**/*.test.ts |

## Memory

wiki: .the-factory/wiki
memory: on

## Limits

max-attempts: 5
max-fix-rounds: 2
ship-squash: yes
panes: auto
pane-timeout-minutes: 30
topic-budget-usd: 10
