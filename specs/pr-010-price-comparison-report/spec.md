# PR-010 Spec - Price Comparison Report

## Objective

Compare trusted current/exported prices against local range guardrails.

## User Need

Before Ratelette can propose any plan, it must prove that it can identify current prices that are below a local floor, above a local maximum, missing range evidence, or based on stale evidence.

## Acceptance Criteria

- Current prices include listing, date, currency, price, source, evidence reference, and observed timestamp.
- Comparison flags below-floor prices.
- Comparison flags above-max prices.
- Comparison flags missing-range dates.
- Comparison flags stale evidence when a freshness window is supplied.
- Reports render as text and JSON.
- Tests use synthetic rows only.

## Out Of Scope

- Live provider fetching.
- Airbnb tip reconciliation.
- Plan generation.
- Provider writes.
- Real operational exports in git.
