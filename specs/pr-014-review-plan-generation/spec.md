# PR-014 Spec - Review-Only Recommendation Plan Generation

## Objective

Turn read-only local reports into review-only plan envelopes without adding any provider write path.

## User Need

After Ratelette compares current prices with local ranges and reconciles Airbnb tips, Franck needs a plan-shaped artifact that says which target should be reviewed. The plan must preserve the safety boundary: no write command, no provider mutation, no raw operational source data in git.

## Acceptance Criteria

- Below-floor current prices recommend `local_min`.
- Above-max current prices recommend `local_max`.
- Screenshot-backed Airbnb tips become candidate targets even when outside the local range.
- Below-floor or above-max Airbnb tips retain review flags while still driving the proposed target.
- `ratelette plan --evidence-manifest ...` emits a `ratelette.plan_envelope/v1` envelope.
- Plan envelopes stay `review-only` and `writes_enabled=false`.
- Stale current-state or range evidence refuses affected plan proposals.
- Tests use synthetic fixtures only.

## Out Of Scope

- Provider writes.
- Live provider fetching.
- An `apply` command.
- Persistent approval workflow storage.
- Real operational source files in git.
