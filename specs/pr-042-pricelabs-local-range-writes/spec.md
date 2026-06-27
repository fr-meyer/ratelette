# PR-042 Spec: PriceLabs Min/Max-Only Floor-Clamp Writes

## Goal

Harden Ratelette's PriceLabs write model so no-tip pricing changes use local min/max bounds only, while fixed New Final Price writes remain gated behind Airbnb-tip or equivalent guest-side evidence.

## Requirements

- Preserve the fixed New Final Price guard: a DSO `price` write requires date-level Airbnb-tip evidence, similarly strong guest-side evidence, or an explicit Franck owner exception.
- Treat no-tip changes as `minmax-only` or `floor-bounds-only`: fixed date-level `min_price` / `max_price` may be sent, but the fixed DSO `price` / UI New Final Price must stay unset.
- For min/max-only payloads, omit both `price` and `price_type` while preserving fixed local min/max bounds. Live evidence showed PriceLabs rejects `price=0` without `price_type` for this shape.
- Model PriceLabs floor clamps explicitly. If computed/customized price is below `min_price` and the final/listing override equals `min_price`, verification may classify the result as a floor clamp rather than a failed clear.
- Do not use `listing_prices.user_price` as computed/customized price or floor-clamp proof; the PriceLabs Customer API defines it as last seen PMS price.
- Do not treat `listing_prices.price == min_price` or GET override `price == min_price` alone as proof of a forbidden fixed final override.
- Document the observed API quirk where a clear/minmax-only response omits `price`, but later readback may still echo `price == min_price`.
- Define a future CLI split: `minmax-only apply` for no-tip dates and `fixed-final apply` only for evidence-backed or explicitly excepted fixed final-price writes.

## Non-Goals

- Do not perform any live provider write as part of this task.
- Do not add delete/recreate fallback for PriceLabs overrides.
- Do not approve rollback automation or a production pilot.
- Do not weaken the explicit approval gate for PriceLabs live writes.
- Do not store real provider screenshots, exports, API keys, or guest data in git.
