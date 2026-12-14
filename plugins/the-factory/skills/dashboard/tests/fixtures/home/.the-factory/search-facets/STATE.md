# STATE: search-facets

phase: build
scale: M
attempt: 3
fix-round: 0
panes: block:01a2f000-0000-7000-8000-000000000003=t3-implementer, block:01a2f000-0000-7000-8000-000000000004=t4-implementer, block:01a2f000-0000-7000-8000-000000000005=t5-test-writer
next: wait for t3, t4 and t5, then merge them into factory/search-facets
updated: 2026-12-14T13:58:40Z

## Repos

| repo | branch | base | approved-tree |
| --- | --- | --- | --- |
| api | factory/search-facets | main | - |
| web | factory/search-facets | main | - |

## Tasks

| id | repo | reqs | agent | model/effort | owns | after | parallel | status | merged | work |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| t1 | api | R1-AC1, R1-AC2 | implementer | sonnet / high | api/src/search/facets.ts | - | no | done | yes | work/t1-implementer.md |
| t2 | api | R2-AC1 | implementer | sonnet / medium | api/src/search/index.ts | t1 | no | done | yes | work/t2-implementer.md |
| t3 | web | R3-AC1, R3-AC2 | implementer | opus / high | web/src/search/* | t1 | yes | running | no | work/t3-implementer.md |
| t4 | web | R4-AC1 | implementer | sonnet/medium | web/src/components/FacetChip.tsx | t1 | yes | running | no | work/t4-implementer.md |
| t5 | web | R3-AC1, R4-AC1 | test-writer | sonnet / medium | web/src/search/*.test.ts | t1 | yes | running | no | work/t5-test-writer.md |
| t6 | api | R2-AC2 | implementer | haiku / low | api/src/search/cache.ts | t2 | no | todo | no | - |

<!--
Written only by the main session.
-->
