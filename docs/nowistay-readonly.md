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
