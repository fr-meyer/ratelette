# Pilot execution journal

This component records execution evidence on the deployment host. It does not enable writes,
call a provider, implement the live pilot runner, open availability, or verify
PriceLabs/Nowistay propagation. The existing live writer gates remain required.
Closed or unapproved dates stay blocked. Live execution requires separate exact owner approval.

## Bound intent

`PilotExecutionJournal.reserve` accepts one concrete PriceLabs min/max-only
batch, the exact live gate, the approved plan, and its approved ledger entry.
It rejects multiple dates, fixed final prices, child propagation, nonpositive
bounds, unsupported currencies, missing evidence references, and mismatches.
The entry must name the same approver, approval timestamp, plan ID and hash.
The gate reference is `approval-ledger:<approved plan hash>`, matching the
existing live writer and operator. The journal separately records the SHA256
of `entry.as_dict()` as `approval_hash`, using the canonical `plan_hash`
function, so the exact ledger entry remains bound to the intent. The caller
must load this entry from trusted approval storage; an in-memory object is
not authenticated authority.

Before obtaining approval, the plan must contain an exact `pilot_scope` object:

- `provider`: `pricelabs`
- `listing_id`, `pms`: exact batch identity
- `exact_dates`: the batch's single canonical date
- `max_dates`: integer 1
- `request_hash`: SHA256 of canonical JSON for
  `{method: "POST", path: batch.path(), body: batch.as_body()}`
- `after_snapshot_path`: exact gate evidence destination

Canonical request JSON uses sorted keys, separators `(',', ':')`, UTF-8 and
`allow_nan=False`. The scope becomes part of the approved plan hash. Changing
PMS, reason, bounds, date, currency or evidence destination requires a new plan
and approval. Existing approval packages lacking this scope cannot be reused.
Execution IDs are ASCII letters/digits/underscore/hyphen, begin with a letter
or digit, and are at most 96 characters. IDs and hashes never become loose paths.

## Durable transitions

Use one durable, private journal root for all runs of this pilot. Its trusted
parent already exists; the journal creates its own root as mode 0700. The
constructor traverses each ancestor from / through directory descriptors with
no symlink following. Ancestors must be owned by root or the current user and
must not be writable by other users. A root-owned sticky shared ancestor such
as /tmp may be traversed before a private/non-writable immediate parent; it
cannot be the journal immediate parent. Parent traversal segments are rejected.

Creation and each later transition use the validated parent descriptor as an
anchor. The parent and journal device/inode identities are bound at construction
and rechecked before every transition. Permission drift, intermediate symlinks
and parent/root replacement block before record access. Descriptors are closed
on success and failure. This detects path replacement for a live instance; it
does not authenticate a newly created root after deletion by the same user.

Records are exclusive, owned regular files, mode 0600, without symlinks or
hardlinks. A nonblocking filesystem lock serializes every transition across
processes.
Journal-busy errors prohibit sending; a later attempt still checks reservations.

1. `reserve` writes and fsyncs an execution index, then the plan intent, fsyncing
   the directory after each. The plan hash and execution ID are both single use.
   The returned handle binds the exact intent digest. Partial failure preserves
   any reservation and requires reconciliation; this API never deletes it.
2. The future caller must complete the existing writer's approval, fresh
   dual-provider state, exact-scope and rollback gates. A reservation alone
   is insufficient authority. Do not change the request after reservation.
3. Call `start_dispatch(handle)` before entering transport. It returns only
   after the marker and directory have been fsynced. Any exception means do not
   send. A crash or timeout after this point means a possible send: never retry
   automatically, including under a different execution ID for the same plan.
4. Record one bounded `record_receipt` with `outcome` and optional `http_status`.
   Never persist raw provider responses, headers, tokens or exceptions here.
5. Independently capture PriceLabs immediate readback, Nowistay propagation,
   after-snapshot evidence and the approved rollback assessment. Receipt
   acceptance does not close those gates or prove the automation gate complete.

`inspect` reports `reserved`, `dispatch-unresolved`, `not-sent`,
`accepted-unverified`, `rejected` or `unknown`. It always reports automatic
retry disabled and provider verification required. A not-sent receipt is
allowed only before dispatch and permanently consumes this execution/plan.
Accepted means only an HTTP 2xx acknowledgment. Rejected is limited to HTTP
4xx excluding 408/409/429; those statuses and 5xx must be treated as unknown.
Neither rejection nor uncertainty authorizes another request or rollback.

## Recovery and limits

Do not manufacture a new ID, clear a reservation, or overwrite a receipt to
recover a crash. First inspect the private journal and trusted provider state,
retain before/after evidence, and obtain a separately reviewed reconciliation
or rollback action. Incomplete/invalid records block further transitions.

The journal guarantees single use only when callers share this retained root
and filesystem locks/fsync work as expected. Deleting the root, using another
root, restoring an old backup, or deliberately modifying files as the same Unix
user can defeat that guarantee. API-level exclusive records and hash checks
are not protection against a compromised operating system or same-user writer.
Keep storage private, durable and backed up; runtime integration and storage
rollout require a later reviewed change. No automatic recovery/garbage collector
or provider transport is installed by this task.

Tests exercise competing processes, shared-lock transitions, restart after an
interrupted send, partial storage/fsync failures, duplicate IDs/plans, changed
intent, payload/approval scope mismatches, unsafe paths, writable ancestors, symlink traversal, parent/root replacement,
permission drift, descriptor cleanup and receipt semantics.
All examples use synthetic data, with no provider network requests.

## Readback comparison component

The separate [pilot readback verifier](pilot-readback-verification.md) can compare
already collected evidence against this sealed journal and the full approved
plan. It adds no provider transport or live runner. Existing plan approval is
insufficient unless it included the verifier property/basis scope before hashing.
Observation matching does not finish the live pilot or authorize another write.

## Recovery comparison component

The separate [pilot recovery assessment](pilot-recovery-assessment.md) binds the
original override envelope into the approved plan and recomputes readback checks
before producing at most a min/max-only review candidate. It does not collect
evidence, execute rollback or grant retry/write authority.
