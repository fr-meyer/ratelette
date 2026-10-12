# Provider Access Check Before a Read-Only Review

The six-month script first runs `python3 -m ratelette.provider_canary` for the first
review date. The canary reads exactly one Nowistay calendar date through the public
REST client and the corresponding PriceLabs observation through the read-only
Customer API client.

Nowistay credentials are resolved from configured environment-variable names or
private files. PriceLabs keeps its existing environment, private-file, or approved
auth-profile resolution. Credential values never enter arguments, receipts, output,
or error text.

The canary binds both observations to the configured listing, PMS, property, date,
and currency. It rejects normalization errors, incomplete coverage, stale or future
observations, and currency mismatch. PriceLabs must report the configured currency.
An availability-only Nowistay row may omit currency.

Success creates a new mode-0600 `provider-canary.json` using exclusive creation. The
proof contains only sanitized scope and freshness metadata, with both write flags
false. Existing files and symlinks are refused. Failure creates no proof and stops the
review.
