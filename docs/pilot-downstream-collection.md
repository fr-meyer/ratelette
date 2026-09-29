# Bounded downstream collection source step

`collect_and_archive_pilot_downstream` wires one accepted, sealed pilot
execution to the existing one-use downstream attempt marker, two sequential
read-only provider observations, and the private two-packet archive. It has no
CLI, schedule, deployment, writer transport, retry, or rollback path.

The trusted caller supplies an authenticated execution, a collector built
from pinned private configuration, and an authenticated collection window.
The window must start after the immediate readback, contain the current time,
and last no more than ten minutes. The function checks the one-date listing,
PMS, property and currency before reserving the marker. It refuses an
existing, partial or foreign downstream record before any provider read.

Reservation is durable and happens before the first read. The same collector
then makes two sequential `after` packets: the first contributes the later
PriceLabs state, and the second contributes the subsequent Nowistay state.
Each collection must finish within the window. The existing archive rechecks
route, packet hashes, chronology, marker and journal binding before sealing the
pair. The function returns only the archive's manual-review state.

A provider error, closed window, process crash or archive failure after
reservation leaves the attempt consumed. Use the read-only
[restart assessment](pilot-downstream-restart.md) to classify the state; never
call this collection step again as a retry. A matched downstream assessment
does not prove provider causality or pilot completion.

This is source preparation. The caller must still authenticate the owner
channel and live pilot approval, retain the approved window in private audit
evidence, establish a GCP runtime entrypoint and monitoring, and pass an
end-to-end rehearsal before any live use. No provider call is made by tests.
The [operator guide](pilot-operator-guide.md) lists manual stop actions.
