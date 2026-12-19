# Spec: search-facets

## Goal

Shoppers narrow search results by brand, price band and rating without a full page reload.

## Non-goals

- Facets on the category pages.
- Saving a facet selection per shopper.

## Requirements

### R1 Facet counts in the search API

- R1-AC1: `GET /search?q=shoe` returns a `facets` object with a count per brand — verify (api): `pnpm test facets` -> pass
- R1-AC2: a facet with zero matches is omitted — verify (api): `pnpm test facets` -> pass

### R2 Facet index

- R2-AC1: the index is rebuilt when a product changes brand — verify (api): `pnpm test index` -> pass
- R2-AC2: facet counts are cached for 60 seconds — verify (api): `pnpm test cache` -> pass

### R3 Facet panel in the web search page

- R3-AC1: choosing a facet updates the result list and the URL — verify (web): `pnpm test Facets` -> pass
- R3-AC2: the panel is usable with the keyboard alone — verify (web): `pnpm test a11y` -> pass

### R4 Active facet chips

- R4-AC1: each active facet shows as a removable chip above the results — verify (web): `pnpm test FacetChip` -> pass
