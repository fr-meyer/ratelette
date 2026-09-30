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

The guarded tests also exercise retained transport references before dispatch,
after a terminal receipt and after receipt failure, plus cross-thread reentry
while HTTP is in flight. They require one fake POST at most and an unresolved
dispatch marker for its exact handle/request. Storage entry or scan delay past
the approval deadline must create no decision; expiry after durable consumption
or while reading its record must begin no provider collection.
If an admitted collection completes after expiry, its exact observation/hash
must remain durably retained while no journal execution, binding or dispatch
is created. Expiry during retention also blocks reservation. Restarting the
approval store and restoring an open clock never permits another attempt.
The supplied transport reference has no public HTTP authority. A paused-marker
regression races retained references before the intended delegate enters,
including one with identical credentials/headers. Only the runner's unshared
capability may enter HTTP, and it rejects different authentication or additional
headers. The private credential value is neither printed nor journaled.
The supplied reference also owns no HTTP opener. Offline regressions prove that
replacing its opener before capture or mutating a retained opener after capture
cannot intercept the request. Production constructs a fresh opener exclusively
inside the private delegate; injection exists only through test mocks.

## Exact-head validation receipt

Committed validation evidence separates historical receipts from the current
source identity. A Git commit cannot contain its own commit SHA. The current
source identity is the SHA256 of `git ls-tree -r HEAD` lines excluding paths under
`.speculoos/`, joined with LF and a final LF. It includes file paths, modes and
Git blob IDs for application code, tests, scripts and documentation.

After the final commit is frozen, run the full offline GCP suite and Speculoos
checks on that exact clean head. Separately scan the complete base-to-head diff
in a disposable checkout. Retain raw receipts privately and create a sanitized
post-commit attestation containing head, base and full tree SHAs, the source
identity above, complete changed-file inventory/count and receipt SHA256s.
Before requesting any hosted review, publish that attestation with the PR body
or an evidence comment, verify its head/base/tree against the live broker state,
and verify its source identity against the committed evidence. A historical
receipt, a matching application tree or a metadata-only change alone does not
satisfy the current exact-head gate. Any new commit requires a new exact-head
attestation. Native authenticated ingress, real shared-root proof and a live
pilot remain separate pending gates.
