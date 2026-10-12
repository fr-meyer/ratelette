# Nowistay Read-Only REST Adapter

Ratelette reads Nowistay only through the public HTTPS API at `https://api.nowistay.com`.
The adapter supports one business operation:

- `calendar.get`: `GET /public/v1/properties/{property_id}/calendar?from=YYYY-MM-DD&to=YYYY-MM-DD`

OAuth uses `POST /public/oauth/token` with `grant_type=client_credentials`, resource
`https://api.nowistay.com/public/v1`, and exact scope `calendar.read`. Tokens that
carry missing or additional scope are refused. The token exchange is the only permitted
POST. Calendar requests use a bounded header-safe bearer token, contain no body, and
are never retried automatically.

The response contract was checked on 2026-10-12 against the published
`https://api.nowistay.com/public/openapi.json` schemas `PublicCalendarResponse`,
`PublicCalendarDay`, and `PublicCalendarRestriction`. Ratelette accepts the documented
camel-case calendar fields and restriction enums. It additionally requires a present,
non-null top-level ISO currency for pricing evidence, rather than silently assuming one
when the public schema returns `null` or omits the optional currency. Contradictory stay
limits or restriction flags/reasons also fail closed.

## Safety boundary

`NowistayClient` fixes the origin, token route, resource, scope, HTTP methods, and
calendar route. It accepts only configured positive property IDs and canonical date
windows of at most 730 days. Default TLS and hostname verification remain enabled.
Redirects, unexpected content types, oversized responses, invalid UTF-8, malformed,
duplicate-key, non-finite, or extended JSON, incomplete coverage, duplicate dates,
cross-property rows, and out-of-window rows fail closed.

Receipts contain only method, route, query, status, timestamps, and a response hash.
They never contain client credentials, access tokens, authorization headers, or raw
provider bodies.

All availability, rate, minimum-stay, stop-sell, arrival/departure restriction,
booking, reservation, channel, and guest-message writes are forbidden. The adapter
has no generic invocation fallback.
