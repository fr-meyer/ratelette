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
