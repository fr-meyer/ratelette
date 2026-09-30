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

The extended accepted-path fixture proceeds through the one-use downstream
attempt marker, two later read-only collection packets, the private pair
archive and restart inspection. It verifies the marker precedes both reads,
the synthetic writer sends only once, a duplicate downstream call reads no
provider, and the result still grants no completion or automation authority.
The `not-sent` fixture confirms that no downstream provider read or attempt
marker is created for an ineligible journal.

This proves the components can be called in sequence with the synthetic
fixtures. It does not exercise GCP scheduling, owner-channel authentication,
live credentials, provider latency, production monitoring or real provider
propagation. A live pilot and reopening a closed stay still require separate exact
approvals.

The additional `tests/test_pilot_live_approval.py` and
`tests/test_pilot_runner.py` rehearse the exact owner-message binding and
guarded source runner described in [the runner guide](pilot-guarded-runner.md).
They forbid socket connects and use only synthetic metadata and provider
responses. Native channel identity and host callback registration remain
outside that local proof.
