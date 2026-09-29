# Supplied downstream pilot observation

`assess_supplied_pilot_downstream` compares one caller-supplied later
read-only observation with the sealed immediate pilot archive. It requires an
accepted-unverified journal receipt, a verified immediate archive and its
durable collection-attempt marker. It checks the exact one-date scope,
collector packet hashes, pinned Nowistay and PriceLabs routes, and that the
later collection started after the immediate one finished. It then reuses the
existing readback verifier with the archived before state and the later
PriceLabs, Nowistay and override states.

A matching result is a **candidate for manual review**. The function makes
no provider call and does not persist the later packet. The caller must
authenticate and retain that packet through a separate trusted, immutable
storage step before it can count as durable downstream evidence. Neither a
matched candidate nor a blocked report proves provider causality, pilot
completion, retry or rollback authority, or readiness for automation.

Synthetic tests cover a later packet, missing immediate archive, wrong
provider route and a packet collected too early. They use local provider
fixtures only. A future GCP runner must add a bounded collection schedule,
one-use downstream attempt marker, immutable archive binding and restart
reconciliation. Live provider writing and the reopening a closed stay remain
separate exact-approval actions.
