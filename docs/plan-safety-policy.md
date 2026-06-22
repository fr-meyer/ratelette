# Plan Safety Policy

Ratelette plan safety policy evaluates review-only plan envelopes before they can become approval-ready.

This layer is local and read-only. It does not apply prices, call providers, or unlock provider writes.

## Status

Plan envelopes now expose:

- `approval_status`: `reviewable` or `approval-blocked`
- `approval_blockers`: policy codes that block approval readiness

The default plan envelope is `reviewable` until an explicit safety policy report marks it otherwise.

## Policy Checks

The V2 policy blocks approval readiness when:

- previous trusted current-state history is missing for a planned listing/date;
- a planned price move reaches the configured absolute delta threshold;
- a planned price move reaches the configured percentage delta threshold;
- a near-term stay date reaches stricter near-term absolute or percentage thresholds.

Previous-state checks use append-only local price history records. Policy evaluation can look up the latest trusted record before the plan creation timestamp.

## Outputs

`evaluate_plan_safety` returns a versioned `ratelette.plan_safety_report/v1` report. Use `mark_plan_safety` to copy the report status and blocker codes onto the plan envelope.

Approval-blocked does not mean the plan is invalid. It means the plan needs additional evidence or human review before it can be treated as approval-ready.
