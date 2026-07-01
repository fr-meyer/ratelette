# PR-011 Spec - Airbnb Price-Tip Reconciliation

## Objective

Reconcile Airbnb price-tip evidence against local ranges so screenshot-backed tips become reviewable price objectives without enabling unattended provider writes.

## User Need

Airbnb tips are the strongest date-level guest-platform price evidence when screenshot-backed. Ratelette needs a report that promotes the tip as the candidate target while preserving below-floor or above-max flags as review context.

## Acceptance Criteria

- In-range tips are marked as `candidate-target`.
- Below-floor tips are marked as `candidate-target` with `below-floor`.
- Above-max tips are marked as `candidate-target` with `above-max`.
- Missing-range tips are `needs-review`.
- Reports explicitly keep `auto_follow_enabled` false to prevent unattended provider writes.
- Tests use synthetic evidence only.

## Out Of Scope

- Airbnb browser automation.
- Screenshot storage in git.
- Airbnb setting writes.
- Provider writes.
- Real operational source files in git.
