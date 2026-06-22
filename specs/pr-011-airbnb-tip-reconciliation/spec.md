# PR-011 Spec - Airbnb Price-Tip Reconciliation

## Objective

Reconcile Airbnb price-tip evidence against local ranges without automatically following tips.

## User Need

Airbnb tips can be useful targets when they fit inside local guardrails, but they can also undercut floors or exceed local maximums. Ratelette needs a report that distinguishes compatible candidate targets from conflicts.

## Acceptance Criteria

- In-range tips are marked as `candidate-target`.
- Below-floor tips are `conflict` with `below-floor`.
- Above-max tips are `conflict` with `above-max`.
- Missing-range tips are `needs-review`.
- Reports explicitly keep `auto_follow_enabled` false.
- Tests use synthetic evidence only.

## Out Of Scope

- Airbnb browser automation.
- Screenshot storage in git.
- Airbnb setting writes.
- Provider writes.
- Real operational source files in git.
