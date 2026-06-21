# PR-005 Spec - PriceLabs Read-Only Connector

## Objective

Add the first PriceLabs connector shell without live writes or committed credentials.

## User Need

Ratelette needs PriceLabs evidence for current prices, override state, price reasons, and market data. Since PriceLabs can also mutate real prices, the connector must enforce a route allowlist before any production credential is used.

## Acceptance Criteria

- Connector exposes only read-only PriceLabs Customer API routes.
- The route allowlist rejects write-like methods and paths.
- Snapshot assembly uses listing detail, overrides, listing prices, and optional neighborhood data.
- Tests run without network access or real API keys.
- Documentation states that min/base/max and override writes are forbidden.

## Out Of Scope

- Live PriceLabs smoke tests.
- Credential storage.
- Production data persistence.
- Price calculation.
- Any provider write path.
