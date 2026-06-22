# PR-039 Spec: Live Apply Gate Checks

## Goal

Add a local `ratelette apply --live-gate` path that validates whether a plan has all evidence required before a future live provider write can be considered.

## Requirements

- The gate must validate the canonical plan hash against a local approval ledger entry with decision `approved`.
- The gate must require a safety report for the same plan with no approval blockers.
- The gate must require reviewable current-state evidence from an evidence workspace manifest.
- The gate must require exact listing/date scope supplied by the caller.
- The gate must require an after-snapshot path for the future post-write readback artifact.
- The gate report must keep `writes_enabled=false` and `provider_writes_enabled=false`.

## Non-Goals

- Do not call PriceLabs, Nowistay, Airbnb, or any provider write transport.
- Do not read or store provider credentials.
- Do not automate rollback.
- Do not approve or run a production pilot.
