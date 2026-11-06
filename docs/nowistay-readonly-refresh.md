# Nowistay Read-Only Refresh

Ratelette supports a direct public REST snapshot and a local JSON input path. Neither
mode writes provider state.

## Live REST snapshot

```bash
ratelette snapshot \
  --nowistay-live \
  --listing demo-listing \
  --property-id 987654 \
  --start-date 2026-12-01 \
  --end-date 2026-12-31 \
  --nowistay-client-id-env NOWISTAY_CLIENT_ID \
  --nowistay-client-secret-env NOWISTAY_CLIENT_SECRET \
  --output-state private/demo/nowistay-current-state.json
```

The live path uses the fixed `calendar.read` client-credentials flow and the exact
calendar GET route. New output is created exclusively with mode 0600. Existing files,
symlinks, incomplete date coverage, and unsafe responses fail closed.

## Local JSON input

```bash
ratelette snapshot \
  --nowistay-input private/demo/nowistay-calendar.json \
  --listing demo-listing \
  --property-id 987654 \
  --observed-at 2026-12-01T10:00:00Z \
  --output-state private/demo/nowistay-current-state.json
```

Local input is labelled `nowistay-local-input` and is not accepted as live provider
proof. It exists for offline normalization and fixture work only.

Both paths normalize official camelCase calendar fields, including `minStay`,
`maxStay`, `stopSell`, `closedToArrival`, and `closedToDeparture`. Zero inventory or
stop-sell is closed. Duplicate dates and transport wrappers are rejected.
