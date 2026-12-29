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
read. The offline rehearsal retains the exact preapproval observation. Live
use would require a separately retained immutable preapproval snapshot and
an explicit drift comparison with the fresh observation, including ownership,
revision, scope and both bounds. This module keeps the existing exact hash
check and cannot supply that missing integration.

At commit time independently retain the digest of the redacted commit
observation. Supply that digest as `commit_hash`. Never derive the expected
digest from the new current observation. A writer may replace an override
with one having identical prices.

## Supplied observation

Pass the original `archive`, `journal` and `execution` handle and a redacted
`observation` dictionary. The only top-level fields are `schema_version`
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

## Restart behavior

A conflict on a bound observation retains one exclusive, fsynced
`assurance_hold_<execution_id>.json` in the existing private evidence
archive. It stores the refusal category, execution references, both archive
digests and an integrity digest. It contains no quote, provider payload or identity
of the writer. The execution journal stays unchanged. Call the same function
with the original handles and no observation after a restart to rediscover
the hold. Replacement inputs cannot clear it. Missing, inconsistent or
damaged local evidence also requires manual investigation.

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
