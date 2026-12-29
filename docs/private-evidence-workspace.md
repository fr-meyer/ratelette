# Private Evidence Workspace

Ratelette can read local evidence files from an ignored private workspace. This lets reports use real operational exports without committing source data to git.

The repository ignores these folders by default:

- `private/`
- `data/`
- `local-evidence/`
- `evidence-private/`
- `reports-private/`

Real Example Lodge exports, screenshots, provider payloads, listing IDs, reservation data, guest data, and business details should stay in those ignored folders or outside the repository entirely.

## Manifest

Create a JSON manifest next to the private files:

```json
{
  "schema_version": "ratelette.evidence_workspace/v1",
  "listing_id": "demo-listing",
  "property_id": "demo-property",
  "files": {
    "ranges": ["ranges.csv"],
    "current_prices": ["current-prices.csv"],
    "airbnb_tips": ["airbnb-tips.csv"],
    "booking_history": ["booking-history.csv"]
  }
}
```

Paths are resolved relative to the manifest file. Absolute paths are accepted for local use, but should not be committed.

## Supported Inputs

`ranges` accepts the normalized range CSV or JSON format from `docs/range-import-export.md`.

`current_prices` accepts CSV or JSON rows with:

- `listing_id`
- `stay_date` or `date`
- `currency`
- `price` or `current_price`
- `source`
- `evidence_ref`
- `observed_at` or `evidence_observed_at`

`airbnb_tips` accepts CSV or JSON rows with:

- `date`
- `price_tip`
- `currency`
- `captured_at`
- `screenshot_ref`
- `note`

Screenshot files themselves should remain private and ignored. The committed code stores only references supplied in private manifests or report output.

`booking_history` accepts CSV or JSON rows with:

- `listing_id`
- `stay_date` or `date`
- `occupancy_status` or `status`
- `currency`
- `adr` and/or `revenue` for booked rows
- `nights`
- `source`
- `evidence_ref`
- `observed_at` or `evidence_observed_at`

The booking-history importer rejects guest/private columns such as guest names, emails, phone numbers, message text, and addresses.

## CLI

Generate a private evidence summary:

```bash
ratelette analyze --evidence-manifest private/example-lodge/manifest.json
```

Generate a price comparison report:

```bash
ratelette analyze --evidence-manifest private/example-lodge/manifest.json --report price-comparison
ratelette analyze --evidence-manifest private/example-lodge/manifest.json --report price-comparison --format json
```

Generate Airbnb price-tip reconciliation:

```bash
ratelette analyze --evidence-manifest private/example-lodge/manifest.json --report airbnb-reconciliation
```

Generate a booking-history, ADR, and occupancy summary:

```bash
ratelette analyze --evidence-manifest private/example-lodge/manifest.json --report booking-history
```

Generate reviewable local ranges from private evidence:

```bash
ratelette analyze --evidence-manifest private/example-lodge/manifest.json --report generated-ranges
```

Apply a private strategy config to generated ranges:

```bash
ratelette analyze \
  --evidence-manifest private/example-lodge/manifest.json \
  --report strategy-ranges \
  --strategy-config private/example-lodge/strategy.json
```

Build a private daily workflow manifest:

```bash
ratelette workflow \
  --daily-snapshot \
  --listing demo-listing \
  --work-dir private/example-lodge/daily \
  --run-date 2026-06-22 \
  --evidence-manifest private/example-lodge/daily/2026-06-22/evidence-manifest.json \
  --strategy-config private/example-lodge/strategy.json
```

Normalize private local Nowistay calendar JSON into a current-price CSV that can be referenced by the manifest:

```bash
ratelette snapshot \
  --listing demo-listing \
  --property-id 987654 \
  --nowistay-input private/demo/nowistay-calendar.json \
  --observed-at 2026-06-22T10:00:00Z \
  --output-current-prices private/demo/current-prices-nowistay.csv \
  --output-state private/demo/nowistay-current-state.json
```

All evidence commands are read-only. Use the [local apply modes](write-path-design.md) to preview a request, check prerequisites or compare snapshots. These commands leave provider state unchanged.
