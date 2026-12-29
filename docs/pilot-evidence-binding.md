# Collected Pilot Evidence Binding

`archive_collected_pilot_pair` binds the read-only collector, sealed execution journal,
and private evidence archive. It has no provider client and makes no network call.

The caller supplies the complete approved plan, journal handle, and two frozen
`CollectedPilotEvidence` records. The adapter accepts only a sealed
`accepted-unverified`, `rejected`, `unknown`, or `not-sent` journal phase. It matches
the complete plan hash and exact listing, PMS, property, currency, and single stay
date.

Each collection record must retain canonical record and snapshot hashes, false
authority flags, exact PriceLabs routes, and exact sanitized Nowistay REST receipts.
A Nowistay collection may contain one calendar GET receipt or one token POST receipt
followed by one calendar GET receipt. The fixed route, property, query dates, status,
clock order, and response-hash shape are revalidated before archival.

The archive remains evidence only. It cannot authorize another provider call, retry,
rollback, scheduler activation, or write.
