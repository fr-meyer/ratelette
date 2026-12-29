# Nowistay Read-Only Refresh

Ratelette supports a direct public REST snapshot and a local JSON input path. Neither
mode writes provider state.

## Live REST snapshot

Use only approved read-only credentials and independently verified scope.

```bash
ratelette snapshot \
  --nowistay-live \
  --listing "$RATELETTE_LISTING_ID" \
  --property-id "$RATELETTE_PROPERTY_ID" \
  --start-date "$START_DATE" \
  --end-date "$END_DATE" \
  --nowistay-client-id-env NOWISTAY_CLIENT_ID \
  --nowistay-client-secret-env NOWISTAY_CLIENT_SECRET \
  --output-state "$NOWISTAY_STATE_PATH"
```

The live path uses the fixed `calendar.read` client-credentials flow and the exact
calendar GET route. New output is created exclusively with mode 0600. Existing files,
symlinks, incomplete date coverage, and unsafe responses fail closed.

## Local JSON input

```bash
ratelette snapshot \
  --nowistay-input private/example-lodge/nowistay-calendar.json \
  --listing example-lodge \
  --property-id 987654 \
  --observed-at 2030-05-01T10:00:00Z \
  --output-state private/example-lodge/nowistay-current-state.json
```

Local input is labelled `nowistay-local-input` and is not accepted as live provider
proof. It exists for offline normalization and fixture work only.

Both paths normalize official camelCase calendar fields, including `minStay`,
`maxStay`, `stopSell`, `closedToArrival`, and `closedToDeparture`. Zero inventory or
stop-sell is closed. Duplicate dates and transport wrappers are rejected.
