# Provider Refresh Contracts

Provider refresh contracts define Ratelette's narrow read-only live-caller boundary.
They do not grant provider write authority and do not unlock an apply workflow.

## Shared rules

- Only explicitly named read operations are accepted.
- Origins, methods, routes, and scopes are fixed per provider.
- Generic invocation is forbidden.
- Unknown providers and write-capable operation names fail before any provider call.
- Contracts and all generated scheduler steps keep `writes_enabled=false` and
  `provider_writes_enabled=false`.

## PriceLabs

PriceLabs stays on the Customer API. The read-only contract permits the existing
listing detail, listing prices, and listing override reads required by Ratelette.
PriceLabs write operations are outside this contract.

## Nowistay

Nowistay uses schema `ratelette.provider_refresh_contract/v2` and permits only:

- operation: `calendar.get`
- scope: `calendar.read`
- method: `GET`
- origin: `https://api.nowistay.com`
- route: `/public/v1/properties/{property_id}/calendar`
- query: `from` and `to`

The OAuth token exchange is fixed separately to `POST /public/oauth/token`. No other
business route or method is permitted.
