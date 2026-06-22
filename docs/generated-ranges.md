# Generated Ranges

Ratelette can generate reviewable local price ranges from private evidence. This is a read-only planning aid: it does not apply prices, call provider write APIs, or replace human approval.

## Evidence Inputs

The generator uses evidence already loaded through a private evidence manifest:

- current prices from provider/read-only exports;
- Airbnb price tips with captured timestamps;
- booked-history ADR rows.

Blank Airbnb capture-template rows are ignored. Available and blocked booking-history rows inform occupancy summaries, but they do not create price points by themselves.

## Range Rule

For each listing/date bucket:

1. Collect price points from current prices, Airbnb tips, and booked ADR.
2. Skip mixed-currency buckets and report a warning.
3. Set `target` to the average of the collected evidence prices.
4. Set `local_min` to the smaller of the target and the minimum evidence price multiplied by the floor ratio.
5. Set `local_max` to the larger of the target and the maximum evidence price multiplied by the ceiling ratio.

Defaults:

- floor ratio: `0.85`
- ceiling ratio: `1.20`

Generated rows use source `generated-evidence-v1` and preserve evidence references from the contributing inputs.

## CLI

```bash
ratelette analyze \
  --evidence-manifest private/example-lodge/manifest.json \
  --report generated-ranges
```

JSON output:

```bash
ratelette analyze \
  --evidence-manifest private/example-lodge/manifest.json \
  --report generated-ranges \
  --format json
```

Custom conservative ratios:

```bash
ratelette analyze \
  --evidence-manifest private/example-lodge/manifest.json \
  --report generated-ranges \
  --range-floor-ratio 0.90 \
  --range-ceiling-ratio 1.15
```

The output is for review and later planning steps only. `ratelette apply` can only generate disabled local dry-run artifacts and cannot write provider state.
