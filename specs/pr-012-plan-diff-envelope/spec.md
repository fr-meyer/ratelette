# PR-012 Spec - Plan/Diff Envelope

## Objective

Generate review-only plan envelopes that can describe proposed price changes without applying them.

## User Need

Ratelette should not produce actionable price changes unless the current state was compared against trusted local ranges. The first plan layer must be explicit about before/after values, evidence, risk flags, and human approval requirements.

## Acceptance Criteria

- Plans are versioned as `ratelette.plan_envelope/v1`.
- Plans are `review-only` and `writes_enabled=false`.
- Plans refuse untrusted current-state comparisons.
- Plans refuse stale current-state evidence.
- Missing local ranges block proposed changes.
- Large deltas are flagged.
- Approval records can be attached as metadata only.

## Out Of Scope

- Provider writes.
- Live provider fetching.
- Persistent approval workflow storage.
- Real operational source files in git.
