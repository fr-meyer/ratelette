# One-date pilot before-admission check

`check_pilot_before` checks one frozen private approval package, a min/max-only
PriceLabs request and a fresh, read-only collector packet before a journal
reservation. It matches the exact plan, ledger entry, request hash, listing,
PMS, property, currency and single date. It verifies collector record hashes,
pinned route receipts and timing, both normalized provider states, and
existing PriceLabs override rows. The synthetic suite exercises tampering,
staleness and fixed final price refusal.

The caller must load the package with owner-supplied exact hashes and approver
from a separate trusted channel, then collect the packet through the configured
GCP reader. A passing check is evidence only. It does not authenticate the
owner channel or independently prove provider origin, create a write gate,
reserve a journal, enable transport, authorize retry or certify a live pilot.
The eventual runner must still build the live gate from current trusted
evidence, reserve one journal intent, use the writer's fresh dual-provider
preflight and journal-bound dispatch, collect after evidence, and archive the
result. No runtime entrypoint is connected here.
