# Offline pilot ownership and guest evidence

`assess_pilot_assurance` is a manual review aid for one previously journaled
execution. It reads the existing private journal, the sealed immediate
archive and the [sealed downstream pair](pilot-downstream-archive.md).
It never contacts a provider, obtains a quote, publishes a draft, retries a
request or restores an override. Every result retains manual review and
denies execution. The runner and scheduler have no connection to this check.

## Evidence to retain separately

The trusted operator must establish the source of each redacted observation
independently. A hash allows comparison only. Use SHA-256 of canonical JSON
with sorted keys, compact separators, ASCII escaping and no non-finite
numbers, as in the pilot archive. Keep the evidence and digests private.

Before approval, the full plan must already contain the existing
[rollback scope](pilot-recovery-assessment.md) and a `pilot_assurance_scope`
object with `draft_hash` and `guest_terms_hash`. These pin the complete draft
and terms objects described below. Adding them later changes the approved
plan hash. A missing prior override, missing owner evidence or an older plan
without those pins cannot establish the required history.

The [guarded runner](pilot-guarded-runner.md) collects a fresh before
observation **after** consuming the owner decision. The rollback digest
covers the whole original override envelope, including observation times.
Even unchanged bounds can therefore yield a different digest on that fresh
read. Version 1 requires the archived observation itself to have the
approved digest. Version 2 can compare separately retained evidence offline.
The runner does not capture these additional inputs or apply this comparison.

At commit time independently retain the digest of the redacted commit
observation. Supply that digest as `commit_hash`. Never derive the expected
digest from the new current observation. A writer may replace an override
with one having identical prices.

## Supplied observation

Pass the original `archive`, `journal` and `execution` handle and a redacted
`observation` dictionary. The version 1 fields are `schema_version`
(`ratelette.pilot_assurance/v1`), `downstream_archive_hash` (the sealed
pair's record hash), `draft`, `commit`, `current` and `guest`. The scope hash
covers the complete collection scope including listing, PMS, property, stay
date and currency.

| Object | Required fields and checks |
| --- | --- |
| `draft` | `draft_id_hash`, `owner_hash`, `base_revision_hash`, `scope_hash`, `before_override_hash`, `request_hash`, `unpublished` and `atomic_commit_or_discard`. Both flags must be true. The request digest covers both bounds. |
| `commit` | `intent_hash`, `draft_hash`, `owner_hash` and a new `revision_hash`. These bind the committed version to the journal intent and the approved draft. |
| `current` | `scope_hash`, `owner_hash`, `revision_hash`, `min_price`, `max_price`, `observed_at`. The owner and revision must both match, even when prices agree. |
| `guest` | `terms`, `nightly_price`, `bookable`, `observed_at`. The guest quote must be bookable and its comparable nightly amount must match the verified downstream provider observation. |
| `guest.terms` | `scope_hash`, `channel` (`airbnb`), `guests`, `nights`, `price_basis` (`nightly`), `min_stay` and `restrictions_hash`. Include the applicable fees, discounts, tax treatment and restrictions in the independently retained terms record. |

Both timestamps require explicit time zones. The current observation follows
the sealed pair, and the guest observation follows the current one. All
three must fall within the last five minutes. Past stay dates are refused.

## Comparing a preapproval snapshot with a fresh read

For `ratelette.pilot_assurance/v2`, keep all the fields above, change
`schema_version` and add `fresh_identity`. Supply two additional keyword
arguments to `assess_pilot_assurance` separately from the observation.

* `preapproval_override` is the private, immutable `override_state` dictionary
  retained before approval. Its complete digest must equal both the approved
  `pilot_rollback_scope.before_override_hash` and the pinned draft's
  `before_override_hash`. Retain the timestamps and evidence reference.
  Never supply a raw provider response.
* `fresh_identity_hash` is the independently retained digest of the entire
  redacted `fresh_identity` object from the fresh read. Bind `execution_id`,
  `draft_hash`, `override_hash` and `observed_at` to the same execution,
  approved draft, full archived fresh override and its exact timestamp.
  Include `owner_hash` and `revision_hash` from independent evidence for
  that read. They must match the approved draft's owner and base revision.
  Never compute the expected digest from the observation under review.

The original observation must precede or coincide with the journaled approval.
Fresh collection starts at or after approval and finishes by dispatch. Both
override envelopes must be within the five minutes before dispatch. Any
fresh row timestamps must fall between collection start and observation.
The listing, PMS, property, currency, stay date, source, listing price and
both fixed bounds must agree. Missing limits, additional controls, an
unbound identity or a different owner or revision all require investigation.
Equal prices alone establish no ownership.

This comparison never changes the recovery decision. Distinct envelope
digests leave the existing recovery check at `approved-rollback-scope-mismatch`
even when all version 2 comparisons agree. Neither version authenticates the
external evidence, authorizes dispatch or provides a live recovery path.

## Restart behavior

A conflict on a bound observation retains one exclusive, fsynced
`assurance_hold_<execution_id>.json` in the existing private evidence
archive. It stores the refusal category, execution references, both archive
digests and an integrity digest. It contains no quote, provider payload or identity
of the writer. The execution journal stays unchanged. Call the same function
with the original handles and no observation after a restart to rediscover
the hold. Replacement inputs cannot clear it. Missing, inconsistent or
damaged local evidence also requires manual investigation.

An unknown schema or a mismatched archive hash cannot create a hold.
Once the schema, its calling arguments and the archive hash match,
unexpected fields and malformed values retain an `invalid-observation`
hold. The archive records only the refusal and its bindings, even when
the supplied value cannot be serialized.

A conflict may first come to light after the five-minute freshness window.
The archived pair's original assessment and storage bindings can still
support a refusal. Both the pair digest and attempt marker are checked
again under lock before retaining the hold. An apparently consistent
observation still requires the full current downstream verification.

A partial return to the original bounds is flagged. A full change back
also remains blocked. This check cannot verify a separate restoration
decision or durable restoration. Even when every comparison agrees,
`independent-verification-required` remains in force. Authentic provider
draft semantics, authenticated writer control, guest enforcement and any
separately approved reversal still need external evidence. No live provider
feature is presumed by this observation format.
