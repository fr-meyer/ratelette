# Verify a saved six-month review

The read-only review script writes `review-receipt.json` in the private run
directory before printing its summary. If verification fails it exits
without a success summary and removes the incomplete run. To check an
existing run separately, supply the expected listing,
property, PMS, currency and inclusive date window from the approved request.
Using the report itself as the source of those values would hide a scope error.

```bash
PYTHONPATH=src python3 -m ratelette.review_receipt \
  --run-dir "$RUN_DIR" --listing "$LISTING_ID" --property-id "$PROPERTY_ID" \
  --pms "$PMS" --currency "$CURRENCY" \
  --start-date "$START_DATE" --end-date "$END_DATE" \
  --output "$RECEIPT_PATH"
```

The command reads nine fixed JSON files under the run directory. It checks
the provider canary, both states and their snapshot results, the review and
approval package under `review/`, the operator result and the summary. Keep the
two directories and files owner-private. Restored copies can be checked in a
different directory. Paths embedded in reports are compared as data and never
opened. A missing, linked, non-private or oversized file (over 8 MiB) fails the
check. No provider credentials, network or live scheduler are needed.

The verifier checks that the review date in `Asia/Seoul` (KST) matches the
first requested date. It also checks the canary time and the recorded
calendar GET interval. It checks the normalized rows against the request and
the stored PriceLabs snapshot against the pilot's strict provider schema.
A booked night's optional numeric `booked_price` is checked separately for
archived reviews. It never substitutes for the nightly rate and does not
change which fields are admitted by the live pilot.
Each requested date must occur exactly once in each provider state and the
review. PriceLabs may include extra dates outside that window. The command
rebuilds the review and approval package using the recorded local ranges and
Airbnb tips, then compares them with the saved outputs. Missing evidence,
normalization errors, changed write controls or inconsistent records cause
a nonzero exit and no new receipt.

With `--output`, the command creates a new mode-0600 file and refuses to
replace an existing file. Omit the option to print the redacted JSON. Store
the receipt independently of the run to compare it after a restore. The
`artifacts_sha256` value hashes the canonical map from each relative filename
to its file's SHA-256 digest. The scope digest binds the expected identifiers,
currency and window. Keep both digests private.

A successful receipt establishes **internal consistency**. For example,
2030-01-01 through 2030-07-01 covers 182 calendar dates. That count says
nothing about elapsed execution time. The receipt reports the saved write
flags and normalization errors. It cannot independently count provider
mutations, authenticate historical files or the original tip screenshots,
verify the discarded raw Nowistay response, verify guest quotes or authorize
any action. The CSV, Markdown and message text are outside this JSON check.
A later replay cannot replace a missing contemporaneous provider audit log.
