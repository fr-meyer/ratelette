# PR-021 Spec - Price History Store

## Objective

Preserve trusted per-date current prices in local append-only history before future approval and write workflows depend on previous state.

## Context

Ratelette can build review-only plans from current evidence, but future safety policies need a durable way to know what the trusted previous price was for a listing/date. This PR adds local storage primitives only; it does not introduce provider writes.

## Acceptance

- SQLite storage includes append-only current-price history rows.
- JSONL sidecars can store the same record shape for simple local archives.
- Records include listing ID, stay date, currency, price, source, evidence reference, observed timestamp, optional plan ID, created timestamp, and metadata.
- Lookup can return the latest record for a listing/date or the latest record before a cutoff timestamp.
- Tests use synthetic data only.

## Out Of Scope

- Applying provider changes.
- Live refresh integration.
- Approval enforcement.
- Committing real price history.
