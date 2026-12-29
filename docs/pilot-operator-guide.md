# One-date pilot operator stop and recovery guide

This guide describes how to review the **source-only** one-date pilot
components. There is no deployed pilot runner or scheduled live write. Use a
private workspace for evidence and keep provider payloads, credentials and
approval records out of GitHub comments and chat. An observation or a
successful synthetic rehearsal never grants permission to run a live pilot.

## Before a live attempt is considered

The operator must independently authenticate the owner approval, the exact
one-date plan and its hashes, the private safety report and evidence bundle,
the original PriceLabs min/max bounds, and the exact PriceLabs request. The
listing, PMS, Nowistay property, currency and date must agree across those
records and the fresh pinned read-only provider observations. Obtain a
**separate exact approval for the live pilot** after these inputs and the
operating window are reviewable. A source merge, a generic approval to
continue development, or an accepted HTTP receipt is not that approval.

Before accepting a decision, independently verify that the stay date is
open and authorized. The trusted operator must configure
`RATELETTE_PILOT_ALLOWED_STAY_DATE` for exactly that date. An unset, empty
or mismatched setting blocks approval. This check leaves the runtime
disabled and cannot change live availability. See the
[approval requirements](pilot-live-approval.md).

The [private decision packet](pilot-decision-packet.md) can freeze the exact
request and short proposed operating window for this separate decision. Its
hash is a review reference, not proof of owner authentication or permission
to send.

The [guarded runner source](pilot-guarded-runner.md) retains one execution ID, one-use journal reservation,
the exact before packet, the dispatch and receipt record, the after-read
attempt marker, and the sealed archive in private storage. Check the
provider access preflight and the stop path before enabling the writer. Keep
closed dates unavailable. Any change beyond the approved one-date request,
including availability, minimum stay, schedule or price, needs a separate decision.

## Stop on an unresolved sequence

| Source result | Operator action |
| --- | --- |
| `sequence-input-blocked` | Stop before transport. Reconcile the exact package, before packet, gate, collector and reserved journal identity. Do not bypass the check with a new object. |
| `journal-unresolved` or `journal-unsealed` | Preserve the journal and investigate dispatch and receipt state. An uncertain send is not safe to repeat. |
| `after-evidence-unresolved` | Inspect the durable after-read attempt and archive state. A failed read or archive does not authorize another collection. |
| `monitor-unresolved` | Inspect the sealed journal and private archive integrity without sending or recollecting. |
| `manual-review` | Read the monitor status and sealed evidence. The sequence itself never declares pilot completion. |

A durable `not-sent` result means the pre-transport refusal was sealed. An
`unknown`, `rejected` or incomplete receipt still needs manual investigation
of possible provider effect. Do not infer a safe retry from an HTTP status or
from missing local evidence.

## After a restart

Run the read-only [after-restart assessment](pilot-after-restart.md) for the
**same execution handle** before considering any further observation.

| Assessment | Meaning and next step |
| --- | --- |
| `journal-unsealed` | Dispatch or receipt is unresolved. Hold all sends and reconcile the journal and provider outcome manually. |
| `no-local-after-evidence` | Neither a complete archive nor an attempt marker was found. This does not prove no read or write occurred; investigate before any new action. |
| `attempt-unresolved` | The after-read attempt marker exists without a complete archive. Do not repeat the read automatically. |
| `archived-after-evidence` | Inspect the verified archive handle and monitor. Its integrity does not authenticate the provider or complete the pilot. |
| Assessment error | Preserve the original files and investigate a partial, copied, foreign or corrupt marker/archive. Do not repair by overwriting evidence. |

The [monitor](pilot-monitor.md) is also read-only. Its
`matched-evidence-manual-review` label means the sealed immediate snapshots
are internally consistent; it does not prove a later downstream change or
provider causality. `recovery-candidate-manual-review` is a proposal to
review original min/max bounds, not a rollback command.
`evidence-blocked-manual-review` and `transport-not-accepted` require
investigation. Every monitor result remains manual.

## Evidence and decision handoff

Record the exact plan and approval-entry hashes, execution ID, journal phase,
before and after collection hashes, archive handle, verified report status,
read provenance, observation times, and any mismatch category in private
storage. Preserve the original sealed records and follow the
[evidence archive checks](pilot-evidence-archive.md). Share a safe summary
with the owner; do not expose raw provider data or private paths in the summary.

The [source-only downstream assessment](pilot-downstream-assessment.md)
checks two sequential later read-only packets and returns only a manual-review
candidate. The [private downstream archive](pilot-downstream-archive.md) can
retain that pair, and the [restart assessment](pilot-downstream-restart.md)
classifies its durable state without provider access. The [bounded downstream
collection source step](pilot-downstream-collection.md) can wire the marker,
two reads and archive in one attempt. The caller still needs an authenticated
schedule, trusted collection and owner-channel approval. If observations
disagree, establish the current provider state
through fresh, scoped reads and seek a new exact owner decision. The original
pilot approval cannot authorize retry, rollback, another date or reopening
closed dates. Any separate recovery action must meet the
[recovery assessment](pilot-recovery-assessment.md) requirements and receive
its own exact approval and write gate.

Use the [offline pilot assessment](pilot-assurance.md) to compare the
approved draft, owner and revision with the observed bounds and guest
quote. Treat a retained conflict as a stop even after a restart or when
prices have stayed the same. Matching evidence still needs manual review.

The current implementation stops at source and synthetic tests. The
[packet-bound approval store](pilot-live-approval.md) and guarded runner now
coordinate one local decision/attempt. The [native approval adapter](pilot-native-ingress.md)
supports offline rehearsal only. Native ingress wiring and its
authentication proof, production downstream collection, operator monitoring
and a live pilot remain separate work. A fully populated fresh private packet
and future UTC window are needed before requesting the exact live decision.
