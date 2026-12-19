STATUS: DONE
risk-review: no — no auth, schema or dependency change
## Tasks
| id | repo | reqs | agent | model/effort | owns | after | parallel | status | merged | work |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| t1 | api | R1-AC1, R1-AC2 | implementer | sonnet / high | api/src/search/facets.ts | - | no | todo | - | - |
## Briefs
### t1
Goal: Add per-brand, per-price-band and per-rating counts to the search response.
Out of scope: the index rebuild (t2) and caching (t6).
Done when: R1-AC1 and R1-AC2 pass; `pnpm test facets`.
### t2
Goal: Rebuild the facet index when a product's brand changes.
Out of scope: counts in the response.
Done when: R2-AC1 passes; `pnpm test index`.
### t3 Facet panel on the search page
Goal: Build the facet panel on the search page and keep the URL in step with the chosen facets.
Out of scope: the chip row above the results (t4).
Done when: R3-AC1 and R3-AC2 pass; `pnpm test Facets a11y`.
### t4: Chips for the active facets
Goal: Show each active facet as a chip that removes it when pressed.
Out of scope: the panel itself.
Done when: R4-AC1 passes; `pnpm test FacetChip`.
### t5
Write tests for the panel and the chips from the spec, not from the components.
Done when: the tests fail before t3 and t4 merge and pass after.
## Contracts
### t3 <-> t4
`useFacets()` returns `{ active: Facet[], toggle(facet): void }`.
## AC coverage
R1-AC1 -> t1
