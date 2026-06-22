# Daily Workflow

Ratelette can build a private daily snapshot/report workflow manifest. The manifest is a checklist of read-only commands and private artifact paths. It does not execute provider calls, store secrets, apply prices, or write to provider systems.

## CLI

```bash
ratelette workflow \
  --daily-snapshot \
  --listing demo-listing \
  --property-id demo-property \
  --work-dir private/example-lodge/daily \
  --run-date 2026-06-22 \
  --observed-at 2026-06-22T10:00:00Z \
  --evidence-manifest private/example-lodge/daily/2026-06-22/evidence-manifest.json \
  --strategy-config private/example-lodge/strategy.json \
  --output-workflow private/example-lodge/daily/2026-06-22/daily-workflow.json \
  --format json
```

The generated manifest includes steps for:

- PriceLabs read-only snapshot command construction;
- Airbnb price-tip capture-template generation;
- generated-range analysis;
- strategy-range analysis;
- current-state report pack generation.

Every step has `provider_writes_enabled: false`.

## Secrets

The manifest names the environment variable used for the PriceLabs read-only API key. It must never contain the key value.

## Outputs

Default per-day paths are under:

```text
<work-dir>/<run-date>/
```

Real workflow manifests and provider outputs should stay in ignored private storage such as `private/`, `data/`, `local-evidence/`, `evidence-private/`, `reports-private/`, or outside the repository.
