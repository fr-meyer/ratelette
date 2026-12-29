# Read-Only Pilot Evidence Collection

`GcpPilotEvidenceCollector` prepares one before or after observation for one configured
listing, PMS, Nowistay property, currency, and canonical date. It returns frozen
in-memory evidence with normalized states, source bodies, untouched override controls,
sanitized receipts, clocks, and hashes. It creates no execution authority.

## Provider boundaries

PriceLabs uses the pinned Customer API client. It permits only the configured listing
detail GET, one-listing `listing_prices` read POST, and the configured listing override
GET. TLS verification is enabled, redirects are refused, and responses are bounded.

Nowistay uses an already configured `NowistayClient` whose property allowlist must be
exactly the collector property and whose required scope must be exactly
`calendar.read`. Collection performs one exact-date calendar GET. A token exchange may
precede the first calendar call. The collector accepts only one sanitized calendar
receipt, or one token receipt followed by one calendar receipt.

## Validation and retention

The Nowistay source must be the exact public calendar schema for the configured
property and date. PriceLabs containers are validated before date filtering so foreign
or unsupported sibling data cannot be ignored. Secret-like keys, nested JSON secrets,
non-finite numbers, duplicate keys, excessive depth, and oversized evidence are
rejected.

The packet records source and normalized snapshot hashes and keeps every authority
flag false, including provider writes, automatic retry, rollback, pilot completion,
and automation readiness. Credentials, tokens, authorization headers, and guest data
must never appear in the packet.
