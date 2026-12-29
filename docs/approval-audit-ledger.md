# Approval Audit Ledger

Ratelette can record local human approval decisions for review-only plan envelopes. This is an audit trail only: it does not enable provider writes and does not create an `apply` path.

## Record A Decision

```bash
ratelette approval \
  --ledger private/example-lodge/approvals.jsonl \
  --record \
  --plan private/example-lodge/review-plan.json \
  --approver demo-approver \
  --decision approved \
  --decided-at 2030-02-01T10:00:00Z \
  --evidence-ref review:1
```

The ledger is JSONL so records can be appended without rewriting prior decisions. Keep real approval ledgers under ignored private storage.

## List A Ledger

```bash
ratelette approval --ledger private/example-lodge/approvals.jsonl
ratelette approval --ledger private/example-lodge/approvals.jsonl --format json
```

The JSON output is versioned as `ratelette.approval_ledger/v1`.

## Fields

Each entry includes:

- `plan_id`
- `plan_hash`
- `approver`
- `decision`
- `decided_at`
- `evidence_refs`
- `note`

The plan hash is a SHA-256 hash of the canonical plan JSON. It helps detect when an approval record no longer matches the exact plan envelope being reviewed.

Supported decisions are:

- `approved`
- `rejected`
- `needs-changes`

## Boundary

Approval records do not unlock writes. Future provider write tasks must still require a fresh current-state comparison, safety policy validation, explicit apply scope, before/after evidence, and a separate audit event.
