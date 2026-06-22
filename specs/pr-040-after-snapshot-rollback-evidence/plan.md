# PR-040 Plan

1. Add a local after-snapshot evidence module that compares plan changes to before/after state files.
2. Wire `ratelette apply --evidence-report` to write JSON and Markdown artifacts.
3. Add tests for verified and unresolved after-snapshot cases.
4. Add documentation and update Speculoos metadata.
5. Run unit tests, compile checks, diff check, and Speculoos validation.
