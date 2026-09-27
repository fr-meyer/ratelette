# Pilot recovery assessment

The evidence-only `build_pilot_recovery_assessment` recomputes the sealed
journal and readback checks before assessing recovery. It makes no provider
request, writes no artifact, and grants no retry or rollback authority. It is
not connected to the live writer, CLI, cron job or pilot runner.

## Preserve the original bounds before approval

Before the owner approves the pilot, add an exact `pilot_rollback_scope` object
to the full plan:

    {
      "policy": "restore-existing-minmax-only",
      "before_override_hash": "<SHA256 of canonical original override envelope>"
    }

Canonical JSON uses sorted keys, separators `(',', ':')`, UTF-8,
`allow_nan=False` and the default JSON ASCII escaping. Hash the entire private
before-override envelope, including identity, timestamps and evidence reference.
That digest becomes part of the approved full plan hash and the immutable
journal intent. Adding it afterwards invalidates the original approval.

The before envelope uses `ratelette.pricelabs.override_readback/v1`, with the
same identity/read-only fields described in [readback verification](pilot-readback-verification.md).
It must contain exactly one existing target-date override with explicit,
positive, ordered min/max values and fixed units. Required row keys are
`date`, `min_price`, `min_price_type`, `max_price` and `max_price_type`.
Optional keys are currency, observed_at, price_type (empty/absent), and price
(null or an explicit zero sentinel). Additional controls, a nonzero price,
a fixed final-price type, a missing bound or a missing/duplicate override row
require investigation.

The private listing-price row must agree with normalized PriceLabs before
evidence and satisfy the existing min/max-only readback classifier. The
before override observation must follow the before listing observation,
precede dispatch, and be at most five minutes old at dispatch. If raw rows
have timestamps, they must also fall in that window and precede the envelope.
Wrong listing, PMS, property, date, currency, source, errors or write flags block.

The before hash authenticates neither the provider nor the operator.
Trusted collection and private source retention remain required. Same-user
or operating-system compromise is outside this component's trust boundary.

## Outcomes

| Status | Meaning |
| --- | --- |
| no-recovery-indicated | The supplied scoped observations match the approved bounds and downstream nightly price, and the original bound evidence is valid. |
| recovery-review-needed | Downstream price differs after all other readback checks passed; a review candidate can describe restoring the original min/max bounds. |
| investigation-required | Transport, approval, original bounds or current observations are uncertain/invalid, controls changed, or restoring unchanged bounds would be redundant. |

Only an accepted-unverified sealed receipt can reach either of the first two
outcomes. Reserved, not-sent, rejected, unknown and interrupted dispatch states
require investigation; a response status alone cannot prove no provider effect.

A candidate is produced only for the verifier's final
`downstream-price-mismatch` result. At that point the verifier has validated
both providers' exact scope, timestamps, common nightly price basis, open
before date, unchanged availability/minimum stay, applied PriceLabs min/max
bounds, price evidence and collection ordering. Every other failure returns
no candidate. The after-override and listing-price rows must satisfy the
readback verifier's explicit field allowlists. Extra restrictions, child-update
flags or unknown controls require investigation and cannot yield a recovery
candidate, even if an extra field is false/null or nightly prices match.
This is a conservative first recovery component, not a general
reconciler for changed controls, wrong bounds or uncertain sends.

The candidate includes the original bounds, exact identity/date/currency,
original and current override hashes, and requirements for a fresh provider
readback and new exact owner approval. It carries no wire request or final
price target. Original nightly prices are observations; restoring min/max
bounds allows PriceLabs to recompute its price and does not promise the
original nightly price will return.

Matching observations mean no recovery is indicated by this comparison.
They do not prove pilot completion, causality, or ongoing stability.
The builder freezes all supplied JSON before comparison and returns safe
categorized errors and six snapshot hashes when the assessment succeeds.
Raw provider error messages are not returned.

## Later execution gate

Before any separately reviewed recovery action, the future operator must
collect fresh scoped provider evidence, check the exact current override
against the assessed snapshot, investigate drift or uncertainty, obtain a
new exact owner-approved recovery plan, and run the existing live writer
and replay/journal gates. The original pilot approval authorizes no recovery
request. This component never sends, retries, removes an override, changes
availability/minimum stay, opens the restricted period, or emits a WhatsApp message.

Trusted collection/provenance, exclusive private archive persistence,
monitoring, runtime integration and a reviewed live recovery runner remain
required. The old generic apply-evidence rollback note does not supply
the exact min/max recovery approval or evidence contract documented here.
