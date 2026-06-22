# PR-035 Plan

1. Add an apply dry-run module that loads review-only plan envelopes and writes local artifacts.
2. Add the CLI `apply` command, with live apply disabled and `--dry-run` required.
3. Add tests for live-apply refusal, dry-run required inputs, and artifact generation.
4. Update docs that described the old no-apply-command state.
5. Update Speculoos metadata and run the standard validation stack.
