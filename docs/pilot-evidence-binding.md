# Collected pilot evidence binding

`archive_collected_pilot_pair` is a source-only adapter between the pinned
read-only collector, the sealed execution journal and the private evidence
archive. It has no provider or transport client and makes no network call.

The caller supplies the complete approved plan, journal handle and two frozen
`CollectedPilotEvidence` records. The adapter accepts only a sealed
`accepted-unverified`, `rejected`, `unknown` or `not-sent` journal phase.
It matches the complete plan hash and exact listing, PMS, property, currency
and single stay date. It requires a before phase completed before the durable
dispatch marker (or not-sent receipt), and an after phase started after the
receipt. Both collection envelopes must retain their canonical hashes,
source hashes and false authority flags. Each of the three normalized state
observation clocks must lie within its collection envelope.

The adapter maps the two collector envelopes into the archive's six
normalized snapshots and four source bodies. The archive then independently
recomputes verification and recovery reports and persists an immutable
private packet. A blocked report can be retained for investigation. The
packet grants no write, retry, rollback, completion or automation authority.

Collection hashes attest to internal integrity of supplied bytes, not
provider identity. The caller must use the reviewed pinned collector and
trusted credential flow. The extended archive stores the four raw response
bodies, normalized states and compact collection records containing route
provenance, clocks and whole-record hashes. It reconstructs both complete
collector packets from the saved fields and checks their hashes before
persistence and on inspection. The archive pins each PriceLabs receipt to the approved listing, method,
query and request body. The Nowistay MCP helper records pinned
route/scope and clocks without an HTTP status or receipt response hash; the
archive checks those fields and binds its saved response body through the
collector's Nowistay snapshot hash. This is an internal integrity link, not
independent provider authentication. The adapter does not authenticate an arbitrary caller-created
`CollectedPilotEvidence` object, so it cannot stand alone as a live runner
or an approval gate. The future runner must also bind the actual writer
request and its exact owner-approved evidence destinations, store a dispatch
marker before transport, seal the receipt and reconcile crashes without
retrying uncertain sends. Live pilot execution needs a separate exact owner
approval. the restricted period remains closed.
