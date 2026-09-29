# Synthetic one-date pilot rehearsal

The cross-component test in `tests/test_pilot_rehearsal.py` exercises one
reserved pilot intent, the existing PriceLabs writer with an in-process fake
transport, a durable journal receipt, pinned-route read-only after collection,
immutable evidence archive and local monitor. The fixture uses synthetic
provider responses and makes no network request to PriceLabs or Nowistay.

A synthetic accepted transport response remains `accepted-unverified`.
The archived observation in this fixture is blocked for manual review, and
the monitor grants no completion, retry, rollback or automation authority.
A writer preflight refusal creates a durable `not-sent` record, calls no
transport and is classified as transport-not-accepted after archiving.

This proves the components can be called in sequence with the synthetic
fixtures. It is not a runtime runner, owner-channel authentication, live
provider gate or evidence of real provider propagation. A live pilot and
reopening a closed stay still require separate exact approvals.
