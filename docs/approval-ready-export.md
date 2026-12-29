# Approval-Ready Plan Export

`ratelette export-approval` writes a local package for human review of a review-only plan.

The command is local-only. It does not call providers, apply prices, or create an approval record.

## Outputs

The command writes these files to the requested output directory:

- `package.json`: machine-readable package with plan summary, diff, evidence links, risk flag counts, safety status, and approval form fields.
- `summary.md`: human-readable review summary.
- `approval-form.md`: a form stub for the human decision.

## CLI

```bash
ratelette export-approval \
  --plan reports-private/example-lodge/plan.json \
  --safety-report reports-private/example-lodge/safety.json \
  --output-dir reports-private/example-lodge/approval-package \
  --evidence-link reports-private/example-lodge/trust.json \
  --evidence-link reports-private/example-lodge/review.json
```

The package includes the canonical plan hash used by the approval ledger. If the supplied plan or safety report is approval-blocked, the export still succeeds but clearly marks the package as `approval-blocked`.

Real approval packages should stay under ignored private storage such as `private/` or `reports-private/`.
