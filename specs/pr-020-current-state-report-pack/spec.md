# PR-020 Spec - Current-State Report Pack

## Objective

Generate a local review pack from available private current-state evidence.

## Context

Ratelette can already build trust reports, price comparisons, review-only plan envelopes, and prioritized review reports one command at a time. Repeated private reviews need one command that regenerates the full pack into ignored local storage and records whether the evidence was reviewable.

## Acceptance

- `ratelette pack --evidence-manifest ... --output-dir ...` writes trust, comparison, plan, review, and manifest artifacts when evidence is reviewable.
- Pack outputs are local files chosen by the caller and are intended for ignored private storage.
- Not-reviewable evidence writes trust, comparison, and manifest files, then skips plan/review outputs.
- Failed pack generation writes a failure manifest whenever possible.
- The command remains read-only and has no provider write or apply path.
- Synthetic tests cover complete, not-reviewable, and failed pack generation.

## Out Of Scope

- Live provider refresh.
- Provider writes.
- Approval recording.
- Committing real operational report packs.
