# GCP live preflight reader

`GcpLivePreflightReader` supplies the `PriceLabsOverrideWriter` live preflight
interface with fresh normalized state from both providers. It makes read-only
calls; it does not create a live apply command, enable the writer, or approve a
price change.

The reader is pinned to one PriceLabs listing, PMS, Nowistay property, and
currency when constructed. A call must request one to seven unique canonical
dates for that same listing and PMS. For each date it invokes only
`get_calendar_ari` through `scripts/openclaw-nowistay-readonly-call.mjs`, with
`RATELETTE_NOWISTAY_MCP_SERVER=ratelette-nowistay-readonly` forced in the child
environment. Temporary tool responses are kept in a private temporary
directory and deleted after normalization. The PriceLabs side uses the
existing `PriceLabsClient` read-only route allowlist and returns only
normalized rows for the requested dates.

A missing OAuth grant, helper error, malformed or oversized response,
incorrect date scope, normalization error, or missing PriceLabs date blocks the
reader. Raw provider responses and credentials are not included in errors.
The writer's existing gate still checks approval, exact approved values,
freshness, Nowistay availability, and both normalized provider states before
any transport request.

The operator must supply PriceLabs credentials through the approved private
runtime path; this module never loads or stores a credential. The current
daily review remains read-only. There is still no production live apply CLI,
write approval package, immediate readback, downstream readback, or pilot
authorization in this change.

On GCP, the PriceLabs half passed a one-date read-only probe on 2026-09-25.
The Nowistay half failed closed because the scoped MCP alias had lost its
OAuth tokens. A complete live dual-provider canary remains pending a renewed
grant or a separately designed durable read path.
