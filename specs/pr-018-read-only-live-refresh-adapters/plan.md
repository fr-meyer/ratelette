# PR-018 Plan

1. Add a Nowistay current-state normalizer for private read-only JSON exports.
2. Normalize calendar/ARI rows into state JSON and current-price CSV evidence.
3. Extend `ratelette snapshot` with `--nowistay-export`.
4. Add fail-closed error handling for missing metadata and bad payload rows.
5. Add a narrow MCP read-only tool allowlist in the Nowistay connector.
6. Document the private export workflow and live adapter boundary.
7. Add synthetic tests and a private smoke run.
8. Run unit, compile, diff, private-data, and Speculoos validation.
