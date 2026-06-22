# PR-016 Plan

1. Add an evidence trust report module.
2. Count evidence rows and summarize source, currency, date-window, and observed-at metadata.
3. Flag missing ranges, missing current prices, listing mismatch, currency mismatch, stale evidence, and missing Airbnb tip timestamps.
4. Render trust reports as JSON and text.
5. Extend `ratelette analyze` with `--report trust`.
6. Gate `ratelette plan` behind the trust report.
7. Add synthetic tests and docs.
8. Generate a private smoke trust report under ignored storage.
9. Run unit, compile, private smoke, and Speculoos validation.
