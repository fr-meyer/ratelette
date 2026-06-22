# PR-027 Spec - PriceLabs Live Read-Only Refresh Caller

## Objective

Add a live-capable PriceLabs snapshot path that can refresh current-price evidence without introducing provider writes.

## Context

Ratelette already has a PriceLabs read-only connector and a provider refresh contract. The missing piece is a CLI path that can use those pieces together: read an API key from the runtime environment, call only the allowed PriceLabs routes, and write private current-state evidence files for later `analyze`, `plan`, `pack`, and approval flows.

## Acceptance

- `ratelette snapshot --pricelabs-live` requires `--listing`, `--pms`, and `--observed-at`.
- The API key is read only from `--pricelabs-api-key-env`, defaulting to `PRICELABS_API_KEY`.
- Missing credentials fail closed without printing secret values.
- The caller asserts the PriceLabs read-only refresh contract before invoking the provider.
- PriceLabs listing prices are normalized into `CurrentPrice` rows.
- Optional state JSON and current-price CSV outputs are written only to caller-provided paths.
- Tests cover the CLI and normalizer with synthetic payloads only.

## Out Of Scope

- PriceLabs write endpoints.
- PriceLabs override mutation.
- Any `apply` command.
- Nowistay live MCP refresh.
- Airbnb browser capture.
- Real Le Reubell payloads or reports in git.
