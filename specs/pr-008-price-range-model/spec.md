# PR-008 Spec - Per-Date Price-Range Model

## Objective

Add the first local price-range model for date-level pricing guardrails.

## User Need

Ratelette needs a trusted local band before it can judge provider prices, Airbnb tips, or future pricing plans. The model must be strict enough to reject stale or contradictory evidence while staying detached from real operational data in git.

## Acceptance Criteria

- A price range includes `local_min`, `target`, and `local_max`.
- Ranges attach to listing, stay date, source, evidence reference, and observed timestamp.
- Currency is normalized to uppercase three-letter codes.
- Positive values and `local_min <= target <= local_max` are enforced.
- Stale evidence is rejected when a freshness window is configured.
- Overlapping validity windows for the same listing/date/source are rejected.
- Tests use synthetic identifiers only.

## Out Of Scope

- CSV or JSON import/export.
- Price comparison reports.
- Airbnb tip reconciliation.
- Plan generation.
- Provider writes.
- Real provider exports, screenshots, reservations, or price tables in git.
