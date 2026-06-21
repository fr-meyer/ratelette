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
