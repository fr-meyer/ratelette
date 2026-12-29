# Private downstream evidence archive

A trusted future runner can call
`seal_supplied_pilot_downstream` after it has consumed the one-use
[downstream read attempt marker](pilot-downstream-attempt.md) and collected two
later read-only packets. The function makes no provider call. It checks that
the first packet started strictly after the marker, the two packets are sequential,
and both match the accepted one-date journal and immediate archive. The
final seal checks packet completion against its recorded time and rejects a
clock reversal before creating the file. It keeps a
blocked assessment as evidence for manual review rather than discarding it.

The archive stores both complete collector packets in one private,
exclusive-create file. The file hash binds the packet hashes, journal,
immediate archive, marker, storage identities and assessment. An interrupted
or partial file remains a stop; a second seal is refused. The restart reader
rechecks those bindings and recomputes the assessment without provider access.
It returns only a handle and a manual-review summary, not provider data or
authority to collect again.

The retained assessment records its pre-seal evaluation, so its
`downstream_evidence_persisted` field is false. The verified archive
state sets `downstream_evidence_persisted` true to represent the durable pair. Neither state authenticates the caller or
the provider origin. A trusted runner must bind collection provenance to the
owner-approved execution and keep the private archive available for operator
review. Matching prices are still only a manual-review candidate; provider
causality, successful pilot completion, retry, rollback, automation and
authority to reopen closed dates are not established.

The [read-only restart assessment](pilot-downstream-restart.md) classifies
missing, unfinished and verified pairs after a process restart. It never
recollects provider evidence.

The synthetic tests use local provider fixtures and cover both a matching
changed-price candidate and blocked evidence. This source boundary is not
wired into a production schedule or live pilot.
