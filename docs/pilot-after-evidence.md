# Read-only after observation and archive

`collect_and_archive_pilot_after` accepts one already sealed journal execution
and its retained before observation. It verifies the exact approved plan,
collector scope, before packet and pinned collection route before any new
provider read. If a complete archive is already bound to the execution, it
returns its verified handle without rereading either provider. A partial,
copied or mismatched archive blocks.

When no archive exists, an immutable private attempt marker is fsynced before
any provider read. If collection, archiving or the process then fails, that
marker blocks a second read until a separately reviewed manual resolution.
The configured collector performs one read-only
`after` observation for the journal's exact date. The existing binder checks
the before/after order, scope, raw-source hashes and sealed journal receipt
before storing an immutable packet. A failed collection or archive remains
unresolved for manual review; the function never retries a provider send.

This source does not reserve a journal, send a provider write, authenticate
the owner channel, authorize rollback, certify provider origin, or mark the
pilot complete. Live runtime wiring and a one-date execution package require
separate review and approval.
