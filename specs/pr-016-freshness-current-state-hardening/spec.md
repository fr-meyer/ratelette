# PR-016 Spec - Freshness And Current-State Hardening

## Objective

Prevent review-only plans from being generated when the evidence bundle is too stale or internally inconsistent to trust.

## User Need

Franck wants Ratelette to compare local ranges, current PriceLabs/Nowistay state, and Airbnb tips without accidentally treating old worksheet evidence as a fresh operational source. Before a plan exists, Ratelette should say whether the evidence is reviewable or too stale to trust.

## Acceptance Criteria

- Trust reports are versioned as `ratelette.evidence_trust/v1`.
- CLI supports `ratelette analyze --evidence-manifest ... --report trust`.
- Trust reports include counts, observed timestamp windows, date windows, currencies, source counts, stale counts, and issue codes.
- Plan generation refuses missing ranges, missing current prices, stale evidence, listing mismatch, currency mismatch, and missing Airbnb tip timestamps.
- Synthetic tests cover fresh, stale, listing-mismatch, and currency-mismatch bundles.
- Private smoke output stays under ignored `private/` storage when generated from real evidence.
- No provider write path, approval ledger, or live fetch command is added.

## Out Of Scope

- Live PriceLabs/Nowistay refresh.
- Browser-based Airbnb tip scraping.
- Approval ledger persistence.
- Provider writes.
- Committed real report output.
