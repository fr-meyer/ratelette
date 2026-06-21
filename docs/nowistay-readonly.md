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
