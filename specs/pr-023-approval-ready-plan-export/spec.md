# PR-023 Spec - Approval-Ready Plan Export

## Objective

Create a private/local package for human review of a review-only plan.

## Context

Ratelette can now generate plans, evaluate safety, and record approvals. Before any future write path exists, the operator needs a clean package containing the exact plan hash, plan diff, evidence references, risk flags, safety status, and a human approval form stub.

## Acceptance

- `ratelette export-approval --plan ... --output-dir ...` writes a package JSON, summary markdown, and approval form markdown.
- The package includes the canonical plan hash used by the approval ledger.
- The package includes plan diff rows, evidence links, risk flag counts, and approval form fields.
- Approval-blocked safety reports clearly mark the package as blocked.
- No provider writes, apply command, or approval recording is added.

## Out Of Scope

- Recording approval decisions.
- Applying prices.
- Live provider refresh.
- Committing real approval packages.
