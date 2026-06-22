# Dry-Run Apply

`ratelette apply` is disabled for live provider writes. Its only supported mode is `--dry-run`, which writes local preview artifacts for review.

The command does not call provider write endpoints, does not need write credentials, and does not mutate PriceLabs, Nowistay, Airbnb, or any provider settings.

## CLI

```bash
ratelette apply \
  --dry-run \
  --plan reports-private/demo/plan.json \
  --output-dir reports-private/demo/apply-dry-run \
  --provider pricelabs
```

Without `--dry-run`, the command exits with an approval-gate error.

## Outputs

The dry run writes:

- `execution-envelope.json`: machine-readable provider payload preview and execution metadata.
- `checklist.md`: human-readable per-date checklist for future live-apply review.

Both artifacts include `writes_enabled=false` and `provider_writes_enabled=false`.

## Approval Boundary

Dry-run artifacts are evidence only. They do not approve, unlock, or imply a future live apply.

A write-capable provider adapter still requires a separate Speculoos task with explicit Example Owner approval, fresh current-state evidence, approval ledger linkage, after-snapshot evidence, rollback evidence, and a small production pilot gate.
