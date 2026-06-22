# PR-032 Spec - Strategy Config

## Objective

Add a read-only strategy configuration layer for adjusting generated ranges with event, weekday, cost, and owner constraints.

## Context

Generated ranges are useful but generic. Ratelette also needs private local strategy rules for high-demand periods, weak weekdays, Christmas-market periods, minimum cost floors, and owner-defined caps before plans become approval-ready.

## Acceptance

- Load and validate `ratelette.strategy/v1` JSON.
- Support date-window/event rules with range multipliers.
- Support weekday rules for weak weekdays.
- Support cost floors and owner min/max constraints by currency.
- Apply strategy config to generated ranges through `ratelette analyze --report strategy-ranges`.
- Warn on conflicting constraints rather than producing invalid ranges.
- Keep output review-only with `writes_enabled: false`.

## Out Of Scope

- Provider writes.
- Real strategy data in git.
- Automatic event discovery.
- Apply/pilot workflow.
