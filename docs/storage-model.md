# Storage Model

Ratelette should keep code and real operational data separate.

## Repository Contents

This private repository may contain:

- schemas;
- fake fixtures;
- CLI code;
- tests;
- docs;
- Speculoos metadata.

It must not contain real Le Reubell production price history, API keys, raw guest data, owner exports, or provider secrets.

If a public/shared package is created later, it must be split from this repository or filtered so it contains only sanitized generic code and documentation.

## Private Operational Data

Recommended local/private root:

```text
memory/personal/airbnb/ratelette/le-reubell/
```

Recommended substructure:

```text
price-history/
  snapshots/YYYY-MM-DD/pricelabs.json
  snapshots/YYYY-MM-DD/nowistay-ari.json
  snapshots/YYYY-MM-DD/airbnb-tips.csv
  date-history.sqlite
  date-history.jsonl
  plans/YYYY-MM-DD-<id>.json
  audits/YYYY-MM-DD-<id>.md
```

## Format Roles

- JSON: raw API snapshots and machine-readable plans.
- SQLite: canonical queryable per-date operational history.
- CSV: human review tables and spreadsheet-friendly exports.
- Markdown: audit reports and decision summaries.

SQLite is enough for one or several properties. A heavier database is not needed for the MVP.

## SQLite MVP Tables

The first SQLite schema is intentionally small:

- `schema_meta`: stores the schema version.
- `snapshots`: immutable raw evidence envelopes from PriceLabs, Nowistay, Airbnb, manual review, or fixtures.
- `date_price_history`: normalized date-level prices and local range evidence derived from snapshots.
- `current_price_history`: append-only trusted current-price observations with source, observed timestamp, optional plan ID, and metadata.
- `plans`: machine-readable future plan payloads, before any apply workflow exists.
- `audit_events`: append-only decision and validation events.

The schema is created by `ratelette.storage.initialize`. Tests use in-memory SQLite databases only.

The current-price history API also supports append-only JSONL sidecars for simple local archives. Both SQLite and JSONL history files belong in private ignored storage when they contain real operational prices.

## Snapshot Envelope

Snapshot JSON envelopes are versioned separately from provider payloads. The first schema lives at `schemas/snapshot-v1.schema.json` and keeps provider-specific data inside `payload`.
