# Live Apply Gate

`ratelette apply --live-gate` validates local evidence required before any future live provider write can be considered.

It does not call PriceLabs or any provider transport. It writes a local gate report with `writes_enabled=false` and `provider_writes_enabled=false`.

## Required Inputs

This offline example uses a fictional listing and date. Set `RATELETTE_PMS` to match the local fixtures.

```bash
ratelette apply \
  --live-gate \
  --plan reports-private/example-lodge/plan.json \
  --approval-ledger private/approvals.jsonl \
  --safety-report reports-private/example-lodge/safety.json \
  --evidence-manifest private/example-lodge/manifest.json \
  --nowistay-state reports-private/example-lodge/nowistay-state.json \
  --pricelabs-state reports-private/example-lodge/pricelabs-state.json \
  --output-dir reports-private/example-lodge/live-gate \
  --provider pricelabs \
  --pms "$RATELETTE_PMS" \
  --exact-listing example-lodge \
  --exact-date 2030-03-20 \
  --after-snapshot-path reports-private/example-lodge/after-snapshot.json \
  --reference-date 2030-02-02 \
  --max-evidence-age-days 5
```

The gate requires:

- an approved approval-ledger entry for the exact plan hash;
- a clean safety report for the same plan;
- reviewable current-state evidence that passes freshness checks;
- normalized read-only PriceLabs and Nowistay state for every exact date, with no provider read errors, a matching listing/PMS/currency, and fresh positive prices;
- an explicit open Nowistay date for the initial pricing-write gate (closed dates fail closed);
- an exact listing/date scope with no duplicates and at most seven dates per run;
- a future after-snapshot path.

## Boundary

A ready gate report is not a production approval. It validates supplied local snapshots but does not fetch providers or bind the report to a writer transport. A real live provider write still requires a fresh PriceLabs and Nowistay read at execution time, an exact approval, transport binding, and immediate/downstream readback. Historical `--reference-date` values are for reproducing read-only reports, not live execution.
