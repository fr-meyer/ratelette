# Supervised one-date pilot decision packet

`prepare_pilot_decision_packet` freezes the existing approved plan and ledger
entry, one exact min/max-only PriceLabs request, a one-use execution ID, and a
short proposed operating window and the intended direct WhatsApp approval
route into one private review object. The packet hash changes if the reason,
bounds, listing, PMS, date, request destination, execution ID, window or
WhatsApp sender/receiver route changes. The requested window must start within 24 hours
and last no more than 10 minutes, measured against the host clock.
The caller cannot supply a clock value.

This source step makes no provider call, journal reservation, live write gate,
scheduler change or approval. Every authority flag is false and the decision
remains `pending-separate-live-approval`. The approved plan and ledger must
already have been loaded against owner-supplied references from a separate
trusted channel. Their hashes establish identity of the bytes, not the identity
of the person who supplied them. The packet hash is a review reference, not a
signature.

Keep the complete packet in private storage for owner review. Only an
authenticated, direct owner message qualifies for consideration. Supply
sender, receiver, account and agent IDs from independently verified host
configuration. This function binds those values to the packet. It cannot
read or authenticate incoming messages.

The [source approval handler](pilot-live-approval.md) verifies the supplied inbound account and sender metadata, the
exact packet hash and scope, a unique unconsumed message ID and an unexpired
window. A forwarded, group, self-chat or wrong-sender message cannot approve
this pilot.

An operator may share a safe summary with the exact packet hash, plan hash, execution ID,
date, listing, min/max values and window, while omitting raw provider data and
private paths. The [guarded runner source](pilot-guarded-runner.md) verifies the owner's separate exact
live-pilot decision against this packet hash and scope, ensures the window is
still open, collects a fresh pinned before observation, repeats all live writer
checks, reserves the shared one-use journal and stops on uncertainty. A changed
packet requires a new decision. The native ingress adapter stays disabled.
The host must authenticate all inbound metadata independently.

The synthetic tests do not contact PriceLabs or Nowistay.
