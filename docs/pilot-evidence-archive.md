# Private pilot evidence archive

PilotEvidenceArchive stores one immutable after-evidence packet per execution
and approved plan in a dedicated private Linux directory. It invokes no provider,
writer, scheduler or delivery service. It is a library component; no live runner,
CLI integration or runtime rollout is added.

## Inputs and journal binding

store_after requires an exact PilotExecutionJournal and PilotExecutionHandle,
the complete owner-approved plan, normalized before/after PriceLabs and Nowistay
states, original/current override envelopes, and four nonempty source response
bodies named pricelabs-before, nowistay-before, pricelabs-after and nowistay-after.

The journal must have an immutable accepted, rejected, unknown or not-sent receipt.
Reserved or interrupted dispatch with no receipt cannot produce a final packet;
the journal retains its durable unresolved-dispatch evidence. An unknown or
rejected receipt stays unverified and cannot grant retry authority.

The full supplied plan hash must match the sealed intent. The archive freezes all
JSON before recomputing the existing readback and recovery reports. Caller-supplied
certification reports are not accepted. Invalid observations can be retained as
blocked evidence with investigation required and no recovery candidate.

The packet retains the sealed journal records, approved plan, all six normalized
snapshots, all four source bodies, their canonical SHA256 digests, derived reports,
and the journal/archive storage device-inode identities. An optional
`collection_records` field retains each trusted collector's route provenance,
clocks, scope, snapshot hashes and whole-record hash. The archive reconstructs
the two complete collector packets from stored states and source bodies and
checks those hashes and chronology before persistence and on inspection.
Older archive packets without collection records remain readable, but cannot
claim this provenance binding. PilotEvidenceHandle binds
execution ID, plan hash, intent hash and the complete packet digest. inspect
checks packet integrity, storage identity and the current immutable journal binding.
It does not rerun historical freshness checks against a later wall-clock time.

## Private storage and replay behavior

Use a separate archive root with already-existing trusted parents. The archive
reuses the reviewed journal storage implementation: no-follow descriptor traversal,
trusted parent/root identity validation, private owner-only regular single-link
files, nonblocking flock, exclusive creation and file/directory fsync. New roots
use mode 0700 and records use mode 0600. Never mix archive and execution records
in the same root.

A packet is stored in archive_<execution-id>.json. Each filename and plan hash
can be consumed only once in this archive root. Existing packets are validated
under the lock before another write; duplicate IDs/plans, malformed partial
records and tampered records fail closed. A failed write or fsync leaves its
file reserved. There is no cleanup, overwrite, retry or automatic retention API.

The final journal comparison and archive write/fsync share a journal lock inside
the archive lock. A changed journal is rejected before a filename is created;
cooperating journal operations cannot change it during the durable commit.
Both locks are nonblocking, so contention produces a safe busy category without
automatic retry. This protects participants using the storage locks, not
same-user/root interference that bypasses them.

Each canonical envelope is limited to 1 MiB; input JSON is bounded and rejects
nonfinite values, non-string mapping keys, excessive nesting and recognized
credential-bearing keys. Supply provider response bodies, never authorization
headers, cookies, credentials or access/refresh tokens. This key check is an
additional guard, not a general detector of secrets hidden in arbitrary values.
The recognized policy folds key case and punctuation, then rejects conventional
credential suffixes (token, secret, password, credential, private/API/access/session/
signing key, cookie and authorization variants) and exact auth/bearer/JWT aliases.
It covers provider/header prefixes such as X-Auth-Token and aws_secret_access_key.
Noncredential metadata such as token_count, secret_version and property_key is
retained. Trusted collection must still exclude secrets carried in arbitrary
values or unconventional fields before calling this library.

The root allows at most 256 packets. Reaching that limit requires a separate
reviewed retention/storage decision; this component never deletes evidence.
Unsafe permissions, symlinks, hardlinks and replaced parents/roots are refused.
Copying packets into another root, or using another journal root with identical
records, does not preserve the storage identity binding. Recovery/migration
requires a future explicitly reviewed workflow.

## What archival means

Hashes bind canonical JSON values and saved identities. They authenticate
neither a provider nor the supplied source body. Trusted scoped collection and
provenance remain a separate required integration. Source names, response
markers and evidence references are assertions supplied by the caller.

All execution, retry, rollback, pilot-completion and automation flags stay false,
including source_authentication_proven. An archived matching report does not
complete the pilot or prove causality. A recovery candidate still requires fresh
provider evidence and a new exact owner approval.

This auxiliary packet does not fulfill the writer gate's after_snapshot_path.
The future live runner must bind and satisfy the exact owner-approved evidence
destinations, collection order and archive location before execution. This
component does not create approval entries, reserve a live operation, send a
request, open the restricted period, or change price/availability/minimum stay.

The filesystem, process and calling operator are trusted. Same-user/root
compromise, loss/deletion of a root, offline copies and alternate independent
roots are outside its global replay/integrity guarantees. Preserve independent
private backups through a separately reviewed process.

## Validation

Synthetic GCP tests cover durable restart/identity binding, recomputed blocked
reports, input freezing, plan mismatch, replay across execution IDs, uncertain
receipts, missing receipts, credential/JSON bounds, source completeness, unsafe
paths/files, tampering, interrupted fsync, partial records, concurrent writers
and capacity. No real provider request is part of this validation.

Directory enumeration failures return only the `storage-error` category and create no evidence packet. The archive explicitly enforces this boundary in addition to the underlying private storage lock.

Later two-packet read attempts use the separate [one-use downstream marker](pilot-downstream-attempt.md). Its source is not yet wired into a runtime collector.
