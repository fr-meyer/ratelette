# Nowistay Read-Only Adapter

Ratelette should not hard-code live Nowistay MCP tool names until the external surface is verified. Instead, the first adapter defines internal read-only operations:

- `property.get`
- `calendar.get`
- `rates.get`
- `reservations.list`
- `channel_settings.get`

These operations are intended to collect availability, rates, minimum stay, stop-sell/CTA/CTD state, reservations, and channel settings for review.

Forbidden operations include any calendar, availability, rate, reservation, channel, or guest-message write.

A later runtime adapter may map these internal operation names to Nowistay MCP/API calls, but it must preserve the read-only allowlist and tests.

The first safe runtime mapping is intentionally narrow:

- `property.get` -> `nowistay__get_property`
- `calendar.get` -> `nowistay__get_calendar_ari`
- `rates.get` -> `nowistay__get_calendar_ari`
- `reservations.list` -> `nowistay__list_bookings`

`channel_settings.get` remains an internal read-only operation, but it has no approved MCP tool mapping yet. A runtime caller must reject unmapped operations instead of falling back to a generic invocation path.

For private exported calendar payloads, see `docs/nowistay-readonly-refresh.md`.

Future live refresh callers must also satisfy the shared provider refresh contract in `docs/provider-refresh-contracts.md`.

## Live Runtime Adapter

`ratelette.nowistay_live` provides the first live-ready runtime adapter for Nowistay.

It is deliberately not a generic Gateway caller. The runtime must provide callables for the approved tool names:

- `nowistay__get_property`
- `nowistay__get_calendar_ari`
- `nowistay__list_bookings`

The adapter maps internal operations to those names, asserts the shared provider refresh contract, and refuses unmapped operations. `channel_settings.get` remains a read-only internal operation, but it still has no approved MCP tool mapping, so the live adapter does not call it.

The live refresh function collects property, calendar, rate, and optional reservation evidence, then normalizes calendar evidence into `CurrentPrice` rows through the existing Nowistay current-state normalizer. It does not expose a direct CLI bridge to OpenClaw/MCP tools because that would require a runtime-specific binding and could accidentally become generic invocation.

Forbidden remains unchanged:

- generic Gateway tool invocation;
- Nowistay calendar/rate/channel/reservation writes;
- guest-message operations;
- committing real Nowistay payloads.

## OpenClaw read-only bridge

`scripts/openclaw-nowistay-readonly-call.mjs` accepts only its listed read tools. Set `RATELETTE_NOWISTAY_MCP_SERVER` to choose a configured MCP server; it defaults to `nowistay` for existing callers. For the GCP daily Ratelette review, select the separate `ratelette-nowistay-readonly` server, whose OAuth scope is `properties.read calendar.read` and whose tool filter exposes only `get_calendar_ari`. The server must be authorized before a live review can run; missing authorization fails the review before a provider read. Neither the server configuration nor this bridge enables provider writes.
