# PR-020 Plan

1. Add a report pack module that writes local artifacts and a manifest.
2. Expose `ratelette pack --evidence-manifest ... --output-dir ...`.
3. Reuse existing trust, comparison, plan, and review report builders.
4. Return nonzero for not-reviewable and failed packs while preserving the manifest.
5. Document the private output workflow.
6. Add synthetic CLI tests for complete, not-reviewable, and failed packs.
7. Update Speculoos metadata.
8. Run unit, compile, diff, and Speculoos validation.
