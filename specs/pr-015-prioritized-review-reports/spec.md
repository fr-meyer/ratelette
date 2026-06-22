# PR-015 Spec - Prioritized Review Reports

## Objective

Make review-only pricing plans readable before Franck performs manual review.

## User Need

The private Le Reubell plan can contain many proposed changes. A raw plan envelope is too dense for operational review. Franck needs a report that groups changes by urgency, date context, reason, and risk so the human review can focus on near-term, large-delta, event, Christmas-market, and weak-weekday cases first.

## Acceptance Criteria

- Review reports are versioned as `ratelette.plan_review_report/v1`.
- Reports include counts by urgency, month, ISO week, reason, risk flag, and tag.
- Reports include `top_actions` sorted by priority score.
- Reports include `needs_human_review` for large deltas, near-term dates, Christmas-market dates, and event/holiday hints.
- CLI supports `ratelette plan --evidence-manifest ... --report review`.
- Private report outputs stay under ignored storage when generated from real evidence.
- No provider write path or `apply` command is added.

## Out Of Scope

- Live provider refresh.
- Approval ledger persistence.
- Provider writes.
- Committed real report output.
