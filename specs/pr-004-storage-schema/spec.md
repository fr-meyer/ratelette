# PR-004 Spec - Storage Schema And Snapshot Envelope

## Objective

Add the first local storage primitives for Ratelette without storing real production data.

## User Need

Ratelette needs durable price history before it can safely compare proposed prices against previous trusted state. The first storage layer should define the local SQLite shape and snapshot envelope while staying disconnected from real provider data.

## Acceptance Criteria

- SQLite schema initialization exists.
- Snapshot records can be inserted and listed.
- Snapshot JSON envelopes include a schema version.
- Tests use temporary or in-memory databases only.
- No real Le Reubell data, provider payloads, guest data, or secrets are committed.

## Out Of Scope

- Provider connectors.
- Migration framework beyond v1.
- Real snapshots.
- CSV exports.
- Plan approval or apply workflows.
