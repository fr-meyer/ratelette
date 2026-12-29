# Apply Evidence

`ratelette apply --evidence-report` compares local before-state and after-snapshot/readback files against a review-only plan.

It does not call providers, read credentials, write prices, or execute rollback. It writes local evidence artifacts with `writes_enabled=false` and `provider_writes_enabled=false`.

## Example

```bash
ratelette apply \
  --evidence-report \
  --plan reports-private/example-lodge/plan.json \
  --gate-report reports-private/example-lodge/live-gate/live-gate-report.json \
  --before-snapshot reports-private/example-lodge/before.json \
  --after-snapshot reports-private/example-lodge/after.json \
  --output-dir reports-private/example-lodge/apply-evidence
```

Outputs:

- `apply-evidence-report.json`: machine-readable verification report.
- `rollback-instructions.md`: manual rollback instructions based on previous-state evidence.

## Statuses

Each planned date cell is classified as:

- `verified`: after-snapshot price/currency matches the plan target.
- `mismatched`: after-snapshot exists but does not match the plan target.
- `missing-before`: previous-state evidence is missing.
- `missing-after`: after-snapshot/readback evidence is missing.

The rollback section is manual only. Any real rollback still requires fresh explicit approval before a live provider write.

## PriceLabs UI Fallback

For PriceLabs writes, the happy path is API-only: write the date-specific
override, then retry API readback until the override row and effective
`listing_prices` row match the approved target. If the approved payload includes
local min/max fields, the override readback must also show those fixed min/max
values.

Manual PriceLabs UI save/refresh, Sync Now, or screenshot confirmation is a
fallback only after repeated API readback mismatch or non-convergence. When used,
record that manual intervention in the private audit package before doing any
further provider write.
