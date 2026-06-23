# PriceLabs Writer Adapter

Ratelette includes a narrow PriceLabs writer module for future live applies. It is disabled by default and is not wired into live CLI execution by this document.

The writer is separate from the read-only PriceLabs client. The existing read-only client keeps its route allowlist and continues rejecting write-like routes.

## Allowed Payload

The first writer supports only the contract subset from `docs/pricelabs-write-contract.md`:

- Customer API route `POST /v1/listings/{listing_id}/overrides`
- one listing per batch
- at most 7 date cells per batch
- `price_type: fixed`
- `date`, `price`, `currency`, and `reason`
- optional local guardrail fields `min_price` / `max_price`, always with `*_price_type: fixed`
- `update_children: false`

When a date has an approved Ratelette local range, the writer should carry that
range into the date-specific override in the same payload as the fixed price.
The fixed price must stay within the supplied min/max range. All other PriceLabs
override fields are rejected or omitted for now.

## Hard Gates

`PriceLabsOverrideWriter` defaults to `writes_enabled=false`. Even if a caller creates it with `writes_enabled=true`, it still refuses to call transport unless the `PriceLabsLiveWriteGate` is complete:

- `live_write_approved=true`
- named approver
- approval reference
- approval timestamp
- plan ID and plan hash
- execution ID
- after-snapshot path
- exact date list matching the batch

## Testing Boundary

Unit tests use an injected fake transport. They do not call PriceLabs, require no live credentials, and do not store secret values.

This adapter is machinery only. A real production write still requires a later run approval and a production pilot approval.
