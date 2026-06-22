# Nowistay Read-Only Refresh

Ratelette can normalize a private Nowistay read-only export into its current-price evidence format. This is still a local read-only workflow: it does not call Nowistay directly, does not use a generic tool invocation endpoint, and does not write provider state.

## CLI

```bash
ratelette snapshot \
  --listing demo-listing \
  --property-id demo-property \
  --nowistay-export private/demo/nowistay-calendar.json \
  --observed-at 2026-06-22T10:00:00Z \
  --output-current-prices private/demo/current-prices-nowistay.csv \
  --output-state private/demo/nowistay-current-state.json
```

The output CSV can be referenced from a private evidence manifest as `current_prices`. The state JSON is a review artifact for inspecting the normalized Nowistay rows.

## Accepted Shape

The normalizer accepts JSON payloads where calendar rows appear directly as a list or under common container keys such as:

- `calendar`
- `calendar_ari`
- `ari`
- `data`
- `items`
- `days`
- `dates`
- `rates`

Rows may use provider-shaped field names such as `date`, `rate`, `price`, `currency`, `min_stay`, `minimum_nights`, `available`, `closed`, `stop_sell`, and `status`.

## Safety Boundary

The refresh path fails closed when:

- `--listing` or `--observed-at` is missing;
- the export is not valid JSON;
- no calendar rows are found;
- a row has an invalid date, price, currency, or minimum-stay value.

Real provider payloads, listing identifiers, screenshots, reservation details, and generated private reports must stay under ignored private storage or outside the repository.

## Live Adapter Boundary

A future live caller may feed JSON into this CLI only after it uses a narrow read-only allowlist. The current allowlisted MCP tool names are:

- `nowistay__get_property`
- `nowistay__get_calendar_ari`
- `nowistay__list_bookings`
- `nowistay__list_properties`

Do not use a generic Gateway `/tools/invoke` bridge for production PMS operations. Write-capable calendar, rate, reservation, messaging, upload, confirm, cancel, or update tools are outside the PR-018 scope.

The shared provider refresh contract in `docs/provider-refresh-contracts.md` makes this boundary testable for future live callers.
