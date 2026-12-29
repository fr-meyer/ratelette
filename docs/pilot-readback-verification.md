# One-date pilot readback verification

`build_pilot_readback_report` reads the sealed execution journal and compares
already collected provider evidence. It performs no network request, provider
write, scheduler update, or rollback. It is not wired into the live writer/CLI.
Live collection and runtime integration remain a later reviewed task.

## Approval and evidence contract

The journal must show one accepted HTTP receipt for its immutable dispatch.
Reserved, not-sent, rejected, unknown or interrupted sends cannot be certified.
The full supplied plan hash must match the journal intent. Before owner approval,
include this additional plan field (it becomes part of the approved plan hash):

```json
{
  "pilot_verification_scope": {
    "property_id": "987654",
    "price_basis": "nightly"
  }
}
```

The example uses a fictional property ID. The actual property ID must match
the trusted Nowistay mapping for the approved PriceLabs
listing/PMS. The collector/operator must establish a common nightly price basis
before requesting approval. Fees, taxes, FX, discounts or other channel price
bases are not inferred or converted. Existing approval packages lacking this
field cannot certify readback. The journal itself retains its earlier contract;
this verifier requires the stronger plan before it can match observations.

Supply exactly one date in each normalized before/after provider state using
the existing `ratelette.pricelabs.current_state/v1` and
`ratelette.nowistay.current_state/v1` schemas. Require the exact listing,
property, PriceLabs PMS, date, currency, source marker, evidence reference and
explicit finite positive price. Every normalized row needs its own timestamp.
Nowistay rows must explicitly provide boolean availability and integer minimum
stay. PriceLabs states must declare read-only mode and disabled writes.

Before observations must precede dispatch by at most ten minutes. After
observations must follow the accepted receipt, be no more than five minutes
old against the verifier's UTC system clock, and never be future or timezone
naive. Row timestamps cannot exceed their envelope timestamp. Nowistay after
observations must follow both the PriceLabs after-state and override read.
Use a collector that reads PriceLabs first, then Nowistay; the current preflight
reader's opposite order is not a post-write collection implementation.

## Override envelope

The future trusted collector must create an exact-date envelope:

- `schema_version`: `ratelette.pricelabs.override_readback/v1`
- `listing_id`, `pms`, `property_id`, `currency`: exact approved identity
- `source`: `pricelabs-readonly`; `mode`: `read-only`; `writes_enabled`: false
- `errors`: empty list; nonempty private `evidence_ref`; UTC `observed_at`
- `overrides`: one unique raw target-date override row, with fixed min/max types
  and bounds exactly matching the approved request
- `listing_price_row`: the same target date, explicit currency and the price
  represented by the normalized PriceLabs after row; retain trustworthy final
  and computed-price evidence if required for a floor clamp

Override rows require exactly the documented date and fixed min/max fields.
Optional fields are currency, observed_at, price_type, and recognized financial
evidence: price, final_price, listing_price, final, listing_override,
computed_price, customized_price, recommended_price, unclamped_price,
price_before_minmax and price_before_min_max. The existing fixed-price and
financial-consistency checks still apply to every supplied alias.
Listing-price rows require date, currency and price; only observed_at and
the same financial evidence aliases may be added. Unknown keys or additional
restriction/write controls in either row invalidate verification, even when
their values are false/null and both providers show matching prices.

The collector must first validate the authoritative provider response;
reject additional controls rather than silently removing them to satisfy this
schema. Never select one row silently from duplicate or conflicting target-date data.
The envelope and source markers are assertions by that collector, not
cryptographic proof of live provider authentication. Hashes bind observations;
they do not authenticate their origin. Preserve trusted collection provenance
and private source snapshots for the eventual pilot audit.

The verifier reuses the existing min/max readback classifier. Fixed final-price
types, missing/wrong bounds, percent units, conflicting financial aliases,
ambiguous echoed floor prices and insufficient final-price evidence block.
A floor echo is acceptable only when trustworthy computed/final evidence
explains the existing floor-clamp classification. A price below the floor or
above the cap is not silently clamped or guessed. The final observed nightly
price must match Nowistay exactly on the approved currency/basis.

The date must already be explicitly open before dispatch, and availability and
minimum stay must remain unchanged afterwards. If a normalized raw status is
present, only open/available/free is accepted; booked, closed and unknown status
cannot contradict an available boolean. Closed, booked or unknown dates
are ineligible; changing those controls needs separate exact approval.
Keep all closed or unapproved dates blocked.

## Report meaning and limits

The verifier copies canonical JSON evidence before comparison, hashes those
copies, and returns categorized blocking codes without raw provider error text.
No artifact file is written by the builder. Future integration must store its
output and source snapshots in exclusive private evidence storage.

`after-state-matched` means the supplied scoped, recent states and override
bounds agree. `price-change-observed` means the before/after nightly observations
differ. `unchanged-price-rehearsal` never proves changed-price propagation.
Neither classification proves causality or completes the live pilot gate.
`automation_ready`, `live_pilot_complete`, `changed_price_propagation_proven`,
write flags and automatic retry permission always remain false.

Immediate and downstream collection, archive persistence, rollback assessment,
monitoring, runtime integration and exact owner execution approval remain
required. Failed/missing observations and uncertain sends require investigation;
this comparison never authorizes retry, rollback or another provider request.

## Recovery comparison component

The separate [pilot recovery assessment](pilot-recovery-assessment.md) binds the
original override envelope into the approved plan and recomputes readback checks
before producing at most a min/max-only review candidate. It does not collect
evidence, execute rollback or grant retry/write authority.
