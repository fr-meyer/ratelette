# Supplied downstream pilot observation

`assess_supplied_pilot_downstream` compares two sequential caller-supplied later
read-only observations with the sealed immediate pilot archive. It requires an
accepted-unverified journal receipt, a verified immediate archive and its
durable collection-attempt marker. It checks the exact one-date scope,
collector packet hashes, pinned Nowistay and PriceLabs routes, and strict
ordering: both later collections follow the immediate one, with the second
starting after the first finishes. Each collector packet reads Nowistay before
PriceLabs; the second packet supplies the Nowistay observation that must follow
the first packet's PriceLabs and override readback. It reuses the existing
verifier with the archived before state and these ordered after states.

A matching result is a **candidate for manual review**. The function makes
no provider call and does not persist either later packet. The caller must
authenticate and retain both packets through a separate trusted, immutable
storage step before it can count as durable downstream evidence. Neither a
matched candidate nor a blocked report proves provider causality, pilot
completion, retry or rollback authority, or readiness for automation.

Synthetic tests cover a matching changed-price candidate, a blocked later
observation, missing immediate archive, wrong provider route and a packet
collected too early. They use local provider fixtures only. A future GCP runner must add a bounded collection schedule,
wiring of the [one-use downstream attempt marker](pilot-downstream-attempt.md),
immutable packet archive binding and restart reconciliation. The
[source-only downstream archive](pilot-downstream-archive.md) now supplies a
private two-packet persistence boundary, but it is not yet wired to a runner. Live provider writing and the reopening a closed stay remain
separate exact-approval actions.
