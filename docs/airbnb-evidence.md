# Airbnb Evidence Ingestion

Ratelette does not have a confirmed Airbnb API for date-level price tips. The first Airbnb evidence layer therefore ingests manual or browser-produced CSV rows.

Supported columns:

- `date` (required)
- `price_tip`
- `currency`
- `captured_at`
- `screenshot_ref`
- `note`

The output is a versioned snapshot with `source: airbnb` and `schema_version: ratelette.airbnb.evidence/v1`.

This layer does not automate Airbnb, edit settings, send messages, or store screenshots in git. Screenshot files should stay in private operational storage, with only local references included in review artifacts.

## Capture Workflow Template

`ratelette snapshot --airbnb-capture-workflow` creates a private capture manifest and a CSV template for manual/browser-produced price-tip evidence:

```bash
ratelette snapshot \
  --airbnb-capture-workflow \
  --listing "$RATELETTE_LISTING_ID" \
  --observed-at 2026-06-22T10:00:00Z \
  --start-date 2026-12-01 \
  --end-date 2026-12-31 \
  --screenshot-prefix screenshots/airbnb \
  --output-airbnb-template private/airbnb-tips.csv \
  --output-state private/airbnb-capture-workflow.json \
  --format json
```

The generated CSV uses the same columns as the ingestion layer, with blank `price_tip` cells for a human or browser-side export to fill in later. `screenshot_ref` values are local references only; the command does not create or inspect image files.

Safety rules:

- no Airbnb login or browser automation;
- no OCR;
- no Airbnb settings writes;
- no guest messaging;
- no screenshot storage in git.
