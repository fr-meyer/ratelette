# PR-027 Plan

1. Add a `pricelabs_refresh` module that normalizes listing-price payloads into current-price evidence and records the asserted provider contract operations.
2. Extend `ratelette snapshot` with a `--pricelabs-live` mode using a named environment variable for the API key.
3. Keep output behavior parallel to the Nowistay snapshot path: private CSV and private state JSON only when paths are supplied.
4. Update PriceLabs read-only docs with the live snapshot command.
5. Add synthetic unit tests for normalization, CLI behavior, missing credentials, and provider-input exclusivity.
6. Update Speculoos task metadata and validate the repo.
