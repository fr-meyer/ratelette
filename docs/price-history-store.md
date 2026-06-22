# Price History Store

Ratelette stores trusted current-price observations in append-only local history before any future approval or write workflow can depend on previous state.

This is local storage only. It does not call providers and does not apply prices.

## SQLite

`ratelette.storage.initialize` creates `current_price_history` alongside the existing snapshot and audit tables.

Each current-price history row stores:

- `listing_id`
- `stay_date`
- `currency`
- `price`
- `source`
- `evidence_ref`
- `observed_at`
- `plan_id`
- `created_at`
- `metadata`

Use `append_price_history` or `append_current_prices` to insert observations. The API only appends records; it does not expose update or delete helpers.

Use `latest_price_history` to retrieve the latest known price for a listing/date. Pass `observed_before` to retrieve the previous state before a planned change or approval checkpoint.

## JSONL

For simple local archives, `append_price_history_jsonl` writes the same record shape as one JSON object per line. `load_price_history_jsonl` and `latest_price_history_from_records` provide the same previous-state lookup behavior for loaded JSONL records.

Real production price history should stay in ignored private storage, for example under `private/`, `data/`, or `reports-private/`.
