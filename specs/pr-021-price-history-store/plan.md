# PR-021 Plan

1. Extend local SQLite schema with `current_price_history`.
2. Add typed current-price history records.
3. Add append helpers for individual records and current-price batches.
4. Add latest and previous-state lookup helpers.
5. Add append-only JSONL helpers and lookup over loaded records.
6. Document the local/private storage workflow.
7. Add synthetic storage tests.
8. Update Speculoos metadata.
9. Run unit, compile, diff, and Speculoos validation.
