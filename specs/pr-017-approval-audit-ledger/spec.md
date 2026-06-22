# PR-017 Spec - Approval/Audit Ledger

## Objective

Add a durable local approval ledger for review-only plan envelopes without introducing provider writes.

## User Need

Before Ratelette can ever apply pricing changes, it needs a clear record of who approved which exact plan and what evidence was attached to that decision. This PR creates the audit foundation while keeping the system read-only.

## Acceptance Criteria

- Approval records are versioned as `ratelette.approval_ledger/v1`.
- Each record stores plan ID, canonical plan hash, approver, decision, timestamp, notes, and evidence references.
- Supported decisions are `approved`, `rejected`, and `needs-changes`.
- Invalid decisions and missing plan IDs fail closed.
- A local JSONL ledger can append records and list records.
- CLI supports recording and listing approval records.
- No provider writes, `apply` command, or live provider calls are added.
- Synthetic tests cover record validation, hashing, persistence, rendering, and CLI behavior.

## Out Of Scope

- Provider write/apply workflow.
- Approval-driven execution.
- Real approval records in git.
- Live PriceLabs, Nowistay, or Airbnb integration changes.
