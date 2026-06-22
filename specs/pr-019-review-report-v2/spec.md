# PR-019 Spec - Review Report V2

## Objective

Make review-only plan reports easier to act on by adding explicit action buckets for common operational review cases.

## User Need

Raw plan envelopes and flat top-action lists are too dense for repeated operational review. Ratelette should surface focused groups for near-term dates, large deltas, Christmas-market/event dates, weak weekdays, below-floor dates, and Airbnb-tip large-delta cases.

## Acceptance Criteria

- Review report JSON remains versioned as `ratelette.plan_review_report/v1`.
- Existing `top_actions`, `needs_human_review`, and `counts` fields remain available.
- JSON adds `action_buckets` and summary bucket counts.
- Text output includes an `Action buckets` section.
- CLI accepts `--bucket-limit` for review reports.
- Synthetic tests cover bucket membership, bucket limiting, JSON shape, text shape, and invalid limits.
- Real report outputs remain private/ignored.
- No provider writes or apply command are added.

## Out Of Scope

- Live provider refresh changes.
- Approval ledger changes beyond consuming the existing plan report flow.
- Provider writes.
- Committing private report output.
