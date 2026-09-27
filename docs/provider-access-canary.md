# Provider access check before a read-only review

The daily six-month script first calls `python3 -m ratelette.provider_canary`
for the first review date. The check reads exactly one Nowistay calendar date
through the scoped `ratelette-nowistay-readonly` alias and obtains the corresponding
PriceLabs observation through its read-only Customer API client. The full review
uses the same scoped Nowistay alias, independent of a broader caller default. It binds both
observations to the configured listing, PMS, property and date and rejects
normalization errors, missing rows, currency mismatch and stale observations.
PriceLabs must report the configured currency explicitly; missing or null currency
blocks the check. An availability-only Nowistay row may omit its currency.

Only sanitized success metadata is written to a new mode-0600
`provider-canary.json` in the private run directory. Provider payloads and
credential-resolution errors are not printed. Failure exits 78 before snapshots,
review generation or audit checkpoint advancement. The cron wrapper returns a
scheduler-visible failure and a safe alert; it requires current-run canary proof
before accepting a report. The configured PMS is included in the review, approval
package and run summary; all must match the canary, and missing or mismatched
PMS values prevent delivery. A successful check proves access and data coverage,
not pricing eligibility, permission to write, or delivery success.

## OAuth renewal evidence

Native `openclaw mcp status --verbose --json` reports the scoped alias's
`authStatus.expiresAt` without exposing credentials. Record that timestamp,
run the bounded calendar check after that timestamp, then reread authorization
status. Success plus a later expiry establishes noninteractive renewal for that
observation. Do not edit stored expiry, force credential invalidation, or claim a
permanent zero-login guarantee. If another authorized consumer renews first,
record that limitation and the observed expiry change.

## Recovery

On failure, preserve the last successful audit checkpoint and review artifacts.
Check native alias authorization separately from schema, transport and provider
permission errors. For missing authorization, use native reauthorization with
only `properties.read calendar.read`; an owner completes browser consent.
Rerun one bounded read before resuming the review. Report delivery is checked
separately through the scheduler's delivery result.

## Durable machine access

Nowistay documents personal API credentials exchanged through
`POST /public/oauth/token` with `grant_type=client_credentials`. Tokens last one
hour and can be replaced with another credential exchange, without browser
consent or a refresh token. Calendar reads require `calendar.read`.
Existing credentials cannot gain permissions through renewal; a replacement
credential is required if that permission is absent.

Create a dedicated credential with only `properties.read` and `calendar.read`,
store it through protected GCP entry, verify its returned scopes and one bounded
calendar read, then review an explicit connector/runtime migration. Preserve
existing credentials used by other consumers. Never put values in chat,
arguments, repository files, reports or logs. No machine-credential migration or
production runtime switch is performed by this code change.

Sources:
- https://www.nowistay.com/help/using-the-nowistay-public-api
- https://api.nowistay.com/public/openapi.json
