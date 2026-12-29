# Six-month read-only review

`scripts/six-month-review-cron.py` wraps `scripts/six-month-review-readonly.sh`.
The scripts can contact live providers. Keep scheduling and delivery disabled
until separately authorized. Running offline tests requires no live credentials.

The date window starts on the current calendar day in `Asia/Seoul` (KST).
Its end date is inclusive. The script uses KST for the run directory name
and the summary. Check the first and last stay dates against the listing’s
local calendar before relying on a report.

## Private configuration

- Explicitly set `RATELETTE_LISTING_ID` and `RATELETTE_PROPERTY_ID` for the
  independently verified listing and property. Use a positive decimal property
  number with ASCII digits and no leading zeros. Verify the `RATELETTE_PMS`
  and `RATELETTE_CURRENCY` settings against that scope.
- Supply `RATELETTE_RANGES_FILE` or set `RATELETTE_EVIDENCE_DIR` to the
  private directory containing `date-price-bands-v4.csv`.
- Set `RATELETTE_RUN_ROOT` to an owner-private output directory for the cron
  wrapper. The wrapper resolves relative output paths from its own working
  directory before starting the shell. Prefer an absolute path outside the
  checkout. Store reports, evidence and receipts outside version control.
- Verify the PriceLabs credential source. `PRICELABS_AUTH_PROFILE` defaults to
  `pricelabs:default`.
- Configure the credential source names `NOWISTAY_CLIENT_ID_ENV` and
  `NOWISTAY_CLIENT_SECRET_ENV`. Private files can be supplied through
  `NOWISTAY_CLIENT_ID_FILE` and `NOWISTAY_CLIENT_SECRET_FILE`. Each final file
  must be an owner-held, single-link regular file with no group or other
  permissions. Final symlinks are refused. Keep credential values out of
  scheduler artifacts, logs and messages.

## Verification

For offline review, use normalized snapshots with the requested listing ID
on both files, the requested property ID on both files when specified and
the requested PMS on the PriceLabs file. Conflicting scope or duplicate
provider dates stop the review before it writes a package. PriceLabs
listing details, price groups, daily prices and overrides must agree on
currency, including when an unlabelled price inherited a default. The review
holds dates with unconfirmed availability, missing listing prices or
incompatible currencies. It never converts amounts. A nonzero override in
`price`, `final_price` or `listing_price` precludes a min/max-only proposal,
even when the override omits its price type.

The review checks listing and currency labels in nested PriceLabs price
groups, including custom response wrappers. Conflicting Airbnb tips at the
latest capture time put that date on hold. The report retains both sources
and excludes the date from the proposal. A trailing undated tip retains
the legacy file-order override behavior.

Check the reviewed source with offline tests and static, architecture and shell
checks first. Obtain separate permission for any live read. The runner performs
a one-date provider canary, a PriceLabs read-only snapshot, a Nowistay public
REST calendar snapshot and the six-month review. Failed runs remove incomplete
run directories. Verify the JSON summary, review, approval package, Markdown
report and message summary. Both write flags must remain false. Check the
[saved review receipt](review-receipt.md) against independently supplied scope.

A successful read cannot authorize scheduling, delivery or provider changes.
Closed or unapproved stays remain blocked. Prices, availability and minimum
stays require separate explicit approval to change.
