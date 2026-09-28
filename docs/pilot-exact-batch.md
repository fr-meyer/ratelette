# Construct the exact one-date pilot request

`build_pilot_exact_minmax_batch` rebuilds a single PriceLabs min/max-only
request from a frozen approved plan and ledger package. The caller supplies
the exact request reason from a separate owner execution package. The
function checks the plan and ledger hashes, one-date scope, nightly property
verification scope, positive bounds and hash of the complete wire request,
including the reason and after-evidence destination.

The first pilot requires an ASCII reason so the request hash has the same
bytes under the current collector and journal serializers. A missing or
changed reason, altered request hash, fixed-final-price instruction, multiple
date, wrong PMS, or mismatched plan and ledger blocks with a safe error.

This builder performs no provider call, creates no journal record or live
gate, and grants no send or retry authority. Before any execution, the caller
must authenticate the external owner references, obtain a fresh before
observation, pass before admission and the live gate, reserve one journal
intent, and separately authorize the exact pilot.
