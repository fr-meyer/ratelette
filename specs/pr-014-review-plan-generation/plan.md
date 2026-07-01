# PR-014 Plan

1. Add a recommendation module for review-only price targets.
2. Convert below-floor and above-max comparison flags into local-range recommendations.
3. Convert screenshot-backed Airbnb tip decisions into candidate target recommendations.
4. Preserve below-floor and above-max tip flags as review context while still recommending the tip.
5. Extend `ratelette plan --evidence-manifest ...` to emit a review-only plan envelope.
6. Add text rendering for plan envelopes.
7. Add synthetic tests and docs.
8. Run unit, compile, and Speculoos validation.
