# Private Evidence Workspace

Ratelette can read local evidence files from an ignored private workspace. This lets reports use real operational exports without committing source data to git.

The repository ignores these folders by default:

- `private/`
- `data/`
- `local-evidence/`
- `evidence-private/`
- `reports-private/`

Real exports, screenshots, provider payloads, listing IDs, reservation data, guest data, and business details should stay in those ignored folders or outside the repository entirely.

## Manifest

Create a JSON manifest next to the private files. These examples use the
fictional Example Lodge, with listing `example-lodge` and property `987654`.
They are offline examples only. Use independently verified identifiers for
any authorized live read.

```json
{
  "schema_version": "ratelette.evidence_workspace/v1",
  "listing_id": "example-lodge",
  "property_id": "987654",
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
  --listing example-lodge \
  --property-id 987654 \
  --work-dir private/example-lodge/daily \
  --run-date 2030-02-01 \
  --evidence-manifest private/example-lodge/daily/2030-02-01/evidence-manifest.json \
  --strategy-config private/example-lodge/strategy.json
```

Normalize private local Nowistay calendar JSON into a current-price CSV that can be referenced by the manifest:

```bash
ratelette snapshot \
  --listing example-lodge \
  --property-id 987654 \
  --nowistay-input private/example-lodge/nowistay-calendar.json \
  --observed-at 2030-02-01T10:00:00Z \
  --output-current-prices private/example-lodge/current-prices-nowistay.csv \
  --output-state private/example-lodge/nowistay-current-state.json
```

All evidence commands are read-only. Use the [local apply modes](write-path-design.md) to preview a request, check prerequisites or compare snapshots. These commands leave provider state unchanged.
