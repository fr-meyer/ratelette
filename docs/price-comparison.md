# Price Comparison Report

Ratelette can compare current/exported date-level prices against normalized local ranges.

Flags:

- `below-floor`: current price is below `local_min`.
- `above-max`: current price is above `local_max`.
- `missing-range`: no local range exists for the listing/date.
- `stale-evidence`: current price or range evidence is older than the configured freshness window.
- `currency-mismatch`: current price currency differs from the range currency.

Reports can be rendered as human-readable text or machine-readable JSON with `schema_version: ratelette.price_comparison/v1`.

This layer expects current prices and local ranges to be supplied from read-only exports or private source packs. It does not fetch providers live, store source exports in git, or write to provider systems.
