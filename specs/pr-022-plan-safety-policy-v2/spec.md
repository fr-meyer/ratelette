# PR-022 Spec - Plan Safety Policy V2

## Objective

Strengthen plan safety rules so review-only plan envelopes clearly indicate whether they are reviewable or approval-blocked.

## Context

Ratelette now has local previous-price history. Future approval/export steps should refuse to treat a plan as approval-ready when previous state is missing or proposed moves are too large for the configured policy.

## Acceptance

- Safety reports are versioned as `ratelette.plan_safety_report/v1`.
- Plan envelopes expose `approval_status` and `approval_blockers`.
- Missing previous-state evidence blocks approval readiness.
- Absolute and percentage delta thresholds block approval readiness.
- Near-term dates use stricter absolute and percentage thresholds.
- Tests use synthetic plans and history only.

## Out Of Scope

- Provider writes.
- Applying approved plans.
- Approval package export.
- Live provider refresh.
