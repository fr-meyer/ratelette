# Pilot evidence monitor

`assess_pilot_monitor` reads only the sealed journal and private after-evidence
archive. It classifies unsealed or missing evidence, an unresolved after-read
attempt, nonaccepted transport, blocked evidence, a recovery candidate, or
apparently matched evidence. Every result requires operator review. Even
matched evidence does not prove provider causality, live pilot completion or
readiness for unattended automation.

The monitor creates no provider request, readback, journal or archive record.
It never retries, repairs, clears a reservation, authorizes rollback or opens
availability. Archive and journal integrity errors return safe categories
without private payloads or paths. A recovery candidate is shown only when the sealed verifier and recovery
reports agree on one downstream price mismatch, contain no other blocker or
unexpected candidate control, and match the journal scope and snapshot hashes.
Its restoration bounds must be valid, ordered prices from the sealed original
override snapshot.
Apparently matched evidence also requires complete, consistent verification and
recovery reports with safe authority flags, scope and snapshot hashes.
Contradictory or additional fields remain blocked evidence. A candidate still requires new exact owner approval and fresh provider readback
before any separate action.
