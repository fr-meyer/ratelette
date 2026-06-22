# Provider Refresh Contracts

Ratelette provider refresh contracts define the narrow live-caller boundary for future read-only refresh adapters.

They are contracts, not provider write adapters. They do not call PriceLabs or Nowistay directly, and they do not unlock any apply workflow.

## Rules

- Only named read-only operations are allowed.
- Only named read-only MCP/tool calls are allowed.
- Generic Gateway invocation tools are rejected.
- Tool or operation names that look write-capable are rejected before any provider call.
- Unknown providers are rejected.

## PriceLabs

Allowed refresh operations:

- `listings.list`
- `listing.get`
- `overrides.get`
- `listing_prices.get`
- `neighborhood_data.get`

Allowed future tool names:

- `pricelabs__listings`
- `pricelabs__get_listing`
- `pricelabs__get_overrides`
- `pricelabs__get_listing_prices`
- `pricelabs__get_neighborhood_data`

## Nowistay

Allowed refresh operations:

- `property.get`
- `calendar.get`
- `rates.get`
- `reservations.list`
- `channel_settings.get`

Allowed current tool names:

- `nowistay__get_property`
- `nowistay__get_calendar_ari`
- `nowistay__list_bookings`
- `nowistay__list_properties`

## Rejected Examples

These are intentionally outside the read-only refresh contract:

- `gateway__tools_invoke`
- `gateway.tools.invoke`
- `pricelabs__update_overrides`
- `pricelabs__set_prices`
- `nowistay__update_calendar_ari`
- `nowistay__set_rates`

Future live adapters should call the contract assertion helpers before invoking any provider surface.
