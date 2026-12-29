# Read-only pilot after-restart assessment

`assess_pilot_after_restart` reads one exact execution journal and its
private after-attempt/archive state. It makes no provider request and creates
no journal or archive record. The journal must already have a sealed receipt
before archive state is consulted.

The returned status is one of:

- `journal-unsealed`: the execution lacks a sealed receipt; inspect the
  journal and transport outcome manually.
- `no-local-after-evidence`: the journal is sealed, but neither a complete
  archive nor an attempt marker exists. This is **not** evidence that no
  provider request or observation occurred.
- `attempt-unresolved`: a durable after-read marker exists without a
  complete bound archive. Do not repeat the provider read automatically.
- `archived-after-evidence`: a complete read-only archive is bound to the
  sealed journal. The result includes its verified handle.

A malformed or missing marker beside an archive, a marker newer than its
archive, a partial or copied archive, or a mismatched journal fails with a
safe error category. Every returned status requires manual review
and keeps write, retry, rollback, completion and automation authority false.
The archive hashes establish local integrity, not independent provider
authentication. This assessment does not authenticate owner approval or
authorize a live pilot.
