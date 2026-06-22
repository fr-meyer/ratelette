# PR-009 Spec - Range Import/Export Helpers

## Objective

Add local CSV and JSON helpers for normalized price-range records.

## User Need

Manual review sheets and local source packs should be usable without committing operational data to git. Ratelette needs import helpers that can read private source files at runtime and report clear errors, plus exports that make normalized review snapshots easy to inspect.

## Acceptance Criteria

- CSV import accepts the PR-008 range fields.
- JSON import accepts a list or `{ "ranges": [...] }` snapshot shape.
- Invalid rows return errors with line or entry references.
- Exported CSV and JSON use normalized values.
- JSON snapshots are versioned as `ratelette.price_ranges/v1`.
- Tests use synthetic rows only.

## Out Of Scope

- Price comparison reports.
- Airbnb tip reconciliation.
- Provider API calls.
- Provider writes.
- Real operational source files in git.
