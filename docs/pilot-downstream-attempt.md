# One-use downstream read attempt marker

`PilotEvidenceArchive.reserve_downstream_collection_attempt` durably consumes
one later two-packet observation attempt for a sealed, accepted one-date pilot.
A trusted future caller must invoke it **before the first later provider read**.
The method itself performs no provider operation.

Reservation requires the same accepted journal and verified immediate archive
used by the [supplied downstream assessment](pilot-downstream-assessment.md).
The private marker binds the execution, plan and intent hashes, current journal
and archive storage identities, immediate archive hash, and the immediate after
collection time. It uses the archive's exclusive private file creation, lock
and fsync boundary. A second reservation is refused, including after a process
restart. Reservation also refuses an orphaned or partial downstream pair
under the same lock, before any provider read. A failed or partial marker
remains a manual stop.

`read_downstream_attempt_state` inspects that marker without provider contact.
It reports `attempt-recorded` or `no-local-downstream-attempt` only after
verifying the immediate source. A missing marker does not prove that no
out-of-band read occurred or authorize a new read. Wrong identity, changed
archive hash, partial record or invalid time blocks safely. Every returned
state requires manual review; all write, retry, rollback, completion,
authentication and automation flags remain false.

This source component does not collect the two later packets, persist them,
decide a collection schedule, clear an attempt, or run in production. A future
runner must bind the marker to two authenticated, time-ordered read-only
packets. The [private downstream archive](pilot-downstream-archive.md) can
retain the pair and its manual comparison; runner integration remains pending. Live provider writing, a pilot run,
recovery and opening the restricted period remain separately approved actions.
