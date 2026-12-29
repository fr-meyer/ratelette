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

Create a JSON manifest next to the private files. The listing and property identifiers below belong to a fictional example.

```json
{
  "schema_version": "ratelette.evidence_workspace/v1",
  "listing_id": "example-lodge",
  "property_id": "987654",
  "files": {
    "ranges": ["ranges.csv"],
    "current_prices": ["current-prices.csv"],
    "airbnb_tips": ["airbnb-tips.csv"]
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

Normalize a private Nowistay read-only export into a current-price CSV that can be referenced by the manifest:

```bash
ratelette snapshot \
  --listing example-lodge \
  --property-id 987654 \
  --nowistay-export private/example-lodge/nowistay-calendar.json \
  --observed-at 2030-02-01T10:00:00Z \
  --output-current-prices private/example-lodge/current-prices-nowistay.csv \
  --output-state private/example-lodge/nowistay-current-state.json
```

All commands are read-only. There is still no provider write or `apply` command.
