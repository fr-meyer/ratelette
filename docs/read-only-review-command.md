# Daily Read-Only Review Command

After merge and immutable staging, the daily GCP job should invoke
`scripts/six-month-review-cron.py`. Keep the existing 20:05 Asia/Seoul
schedule, delivery destination, timeout, and failure-alert policy.

Configure the runtime with `RATELETTE_RUN_ROOT` and the credential source names
`NOWISTAY_CLIENT_ID_ENV` and `NOWISTAY_CLIENT_SECRET_ENV`. Optional private file paths
may be supplied through `NOWISTAY_CLIENT_ID_FILE` and
`NOWISTAY_CLIENT_SECRET_FILE`; each final file must be an owner-held, single-link regular
file with no group or other permissions. Final symlinks are refused. Do not place
credential values in scheduler artifacts.

The shell runner performs a one-date provider canary, a PriceLabs read-only snapshot,
a Nowistay public REST calendar snapshot, and the six-month review. Partial run
directories are removed on failure. A successful run requires the JSON summary,
review, approval package, Markdown report, and message summary, all with both write
flags false.

Rollout sequence:

1. Pass unit, static, architecture, and shell checks from the reviewed immutable source.
2. Pass a one-property, one-date read-only canary.
3. Pass one complete six-month read-only review.
4. Replace only the disabled job payload and runtime path while preserving schedule,
   destination, timeout, and alerts.
5. Run one bounded visible read-only proof before enabling the recurring job.

Provider writes, availability or minimum-stay changes, and opening the restricted period remain
separate approval gates.
