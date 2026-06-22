# PR-031 Spec - Evidence-To-Range Generation

## Objective

Add a deterministic read-only engine that turns private evidence into reviewable `local_min`, `target`, and `local_max` ranges.

## Context

Ratelette can now ingest current prices, Airbnb price-tip evidence, and booking-history ADR/occupancy records. The next missing link is a repeatable local engine that produces draft ranges from that evidence before strategy-specific adjustments are added.

## Acceptance

- Generate `PriceRange` records from current prices, Airbnb tips, and booked-history ADR.
- Use configurable conservative floor and ceiling ratios around evidence-derived targets.
- Preserve evidence references and latest observation timestamps on generated ranges.
- Skip mixed-currency buckets with warnings instead of converting currencies.
- Render generated ranges through `ratelette analyze --report generated-ranges`.
- Keep all output review-only with `writes_enabled: false`.

## Out Of Scope

- Provider writes.
- Currency conversion.
- Event, cost, Christmas-market, or owner strategy rules.
- Real operational evidence in git.
- Any `apply` command.
