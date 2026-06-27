# PR-042 Plan

1. Update the writer contract and docs to name `minmax-only` / `floor-bounds-only` separately from fixed final-price target overrides.
2. Keep the fixed New Final Price evidence guard in the writer path.
3. Add or refine writer helpers for min/max-only correction payloads that omit both `price` and `price_type`.
4. Update verification semantics to allow `floor-clamp-verified` when breakdown evidence shows computed/customized price below min and final/listing override equal to min.
5. Add synthetic tests for no-tip guard rejection, minmax-only payload shape, floor-clamp verification classification, and `user_price` not being treated as floor-clamp proof.
6. Sketch or implement the CLI contract that separates `minmax-only apply` from `fixed-final apply`.
7. Run unit tests, compile checks, diff check, and Speculoos validation.
