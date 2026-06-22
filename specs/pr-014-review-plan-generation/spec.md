# PR-014 Spec - Review-Only Recommendation Plan Generation

## Objective

Turn read-only local reports into review-only plan envelopes without adding any provider write path.

## User Need

After Ratelette compares current prices with local ranges and reconciles Airbnb tips, Franck needs a plan-shaped artifact that says which target should be reviewed. The plan must preserve the safety boundary: no write command, no provider mutation, no raw operational source data in git.

## Acceptance Criteria

- Below-floor current prices recommend `local_min`.
- Above-max current prices recommend `local_max`.
- Airbnb tips inside the local range become candidate targets.
- Airbnb tips outside the local range stay conflicts and are not followed.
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
