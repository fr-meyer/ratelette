# Live Apply Gate

`ratelette apply --live-gate` validates local evidence required before any future live provider write can be considered.

It does not call PriceLabs or any provider transport. It writes a local gate report with `writes_enabled=false` and `provider_writes_enabled=false`.

## Required Inputs

```bash
ratelette apply \
  --live-gate \
  --plan reports-private/demo/plan.json \
  --approval-ledger private/approvals.jsonl \
  --safety-report reports-private/demo/safety.json \
  --evidence-manifest private/demo/manifest.json \
  --output-dir reports-private/demo/live-gate \
  --provider pricelabs \
  --pms channex \
  --exact-listing demo-listing \
  --exact-date 2026-12-24 \
  --after-snapshot-path reports-private/demo/after-snapshot.json \
  --reference-date 2026-06-23 \
  --max-evidence-age-days 5
```

The gate requires:

- an approved approval-ledger entry for the exact plan hash;
- a clean safety report for the same plan;
- reviewable current-state evidence that passes freshness checks;
- exact listing/date scope;
- a future after-snapshot path.

## Boundary

A ready gate report is not a production approval. It is local evidence that the prerequisites are present. A real live provider write still requires a fresh explicit approval before the run.
