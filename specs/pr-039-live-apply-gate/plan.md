# PR-039 Plan

1. Add a provider-neutral live gate module that reads local plan, ledger, safety, and evidence files.
2. Wire `ratelette apply --live-gate` to emit a local report artifact without provider execution.
3. Add tests for a passing gate and fail-closed cases.
4. Update documentation and Speculoos metadata.
5. Run unit tests, compile checks, diff check, and Speculoos validation.
