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
without private payloads or paths. A recovery candidate must receive new
exact owner approval and fresh provider readback before any separate action.
