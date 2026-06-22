# Apply Evidence

`ratelette apply --evidence-report` compares local before-state and after-snapshot/readback files against a review-only plan.

It does not call providers, read credentials, write prices, or execute rollback. It writes local evidence artifacts with `writes_enabled=false` and `provider_writes_enabled=false`.

## Example

```bash
ratelette apply \
  --evidence-report \
  --plan reports-private/demo/plan.json \
  --gate-report reports-private/demo/live-gate/live-gate-report.json \
  --before-snapshot reports-private/demo/before.json \
  --after-snapshot reports-private/demo/after.json \
  --output-dir reports-private/demo/apply-evidence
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
