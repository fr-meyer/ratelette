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

Fixed New Final Price writes are additionally policy-gated. A plan-to-writer
conversion must include date-level Airbnb price-tip evidence, similarly strong
guest-side evidence, or an explicit owner exception. If that evidence is absent,
the writer must refuse the fixed-price batch and the operator should use a
min/max-only correction path instead.

## Clear Final Price, Keep Min/Max

The writer also has a narrow correction path for a date that should have local
min/max bounds but no fixed New Final Price. It omits both `price` and
`price_type`, and sends only fixed `min_price` / `max_price` fields.

Live evidence on 2026-06-26 showed PriceLabs rejects `price: 0` without
`price_type` for this min/max-only write shape with HTTP 400.

Allowed fields for this correction path:

- `date`
- no `price`
- no `price_type`
- `currency`
- `min_price` with `min_price_type: fixed`
- `max_price` with `max_price_type: fixed`
- `reason`
- `update_children: false`

This path must use the same live gate as fixed-price writes. Readback must keep
min/max present and classify the final-price state instead of failing on a
single echoed number:

- `minmax-only-verified`: min/max are present and no fixed final price is shown.
- `floor-clamp-verified`: breakdown evidence shows the computed/customized
  price below `min_price`, and final/listing price equals `min_price`.
- `minmax-readback-ambiguous`: `price == min_price` is echoed without breakdown
  proof. This is not enough by itself to prove a forbidden fixed New Final Price.
- `fixed-final-present`: readback has a price value that is not explained by
  the local min floor.

PriceLabs `listing_prices.user_price` is the last seen PMS price, not the
computed/customized PriceLabs price. Do not use it as floor-clamp proof.

Before this path sends any transport request, the writer must receive fresh live
PriceLabs override readback for the exact batch scope. If that readback shows an
existing fixed final price / final override for any batch date, the min/max-only
write must hard-stop before transport. This is intentionally stricter than the
post-write readback classification: min/max-only maintenance is not allowed to
touch dates that already carry a fixed final PriceLabs override, regardless of
whether the note looks Airbnb-tip-backed.

It must not fall back to delete/recreate behavior without a separate approval.

## Future CLI Split

The eventual live CLI should expose no-tip writes separately from target-price
writes:

- `minmax-only apply`: sends fixed local min/max bounds and clears any fixed New
  Final Price state only when the approved preflight confirms no conflicting
  existing fixed final price. The default payload omits both `price` and
  `price_type`.
- `fixed-final apply`: sends `price` / `price_type: fixed`, and is available
  only with date-level Airbnb tip evidence, equivalent guest-side evidence, or
  an explicit owner exception.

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

## Live transport preflight

The production writer now requires a ready `ratelette.live_apply_gate/v1` report whose approved plan hash, approver, listing, PMS, exact dates, and after-snapshot path match the execution gate. The writer also recomputes the supplied plan hash and compares every approved date, currency, final price or min/max bound to the outgoing batch. The report must be less than ten minutes old. Immediately before each PriceLabs transport call, an injected read-only reader must return fresh normalized Nowistay and PriceLabs state for those exact dates. Both provider snapshots and their date rows must be no more than ten minutes old; any closed Nowistay date, missing row, read error, currency mismatch, or scope mismatch blocks transport.

The writer is still disabled by default. No production preflight reader is wired by this change, so enabling writes alone cannot send a PriceLabs request. The operator's existing apply-approved package continues to use an Ratelette's concrete local fake transport and reports no provider write. A later live orchestration change must supply the reader, persist after-snapshot evidence, and prove immediate and downstream readback before any pilot.

## GCP read-only preflight source

`GcpLivePreflightReader` now implements the writer's dual-provider preflight
interface for the GCP runtime. It is documented in
[`live-preflight-reader.md`](live-preflight-reader.md). Constructing or using
this reader does not turn on the writer. The production apply entrypoint,
readback, and separately approved pilot remain future work.
