# Journal-bound pilot transport boundary

`JournalBoundPriceLabsTransport` is an unpublished source component for
the future one-date PriceLabs pilot runner. It grants no approval or write
authority by itself. It must be supplied only as the transport of the
existing PriceLabs writer after trusted approval loading and its exact live
gate and fresh dual-provider preflight have passed. Calling the boundary
directly is outside the runner contract.

A boundary instance is single-use. It compares the exact method, path and
body against the sealed journal intent using the journal's canonical JSON
serialization, which preserves boolean, integer and decimal JSON types. A
mismatch sends nothing. On the
first valid request it durably writes the journal dispatch marker before
calling the supplied transport. If that marker fails, it sends nothing.
This placement matters because the writer performs read-only checks before
its transport call; a preflight refusal can be recorded as not-sent while
the journal is still reserved.

Only bounded outcome and HTTP status metadata enter the journal. A 2xx
response becomes accepted-unverified, a 4xx except 408/409/429 becomes
rejected, and all other or malformed responses become unknown. A transport
exception after the marker is unknown even if its text suggests that no
request was sent. The exception text and provider response body are never
returned or persisted by this boundary. A process interruption after the
marker can leave dispatch-unresolved; it must be investigated and is never
automatically retried. A failed receipt write is likewise unresolved.
A synthetic test restarts after a successful fake transport response whose receipt write fails; the journal remains dispatch-unresolved and blocks another send.

If the writer refuses during its read-only gate or preflight before calling
the transport, the caller may invoke mark_not_sent() once on that same
boundary. It first durably records a distinct no-send stop marker, then a
terminal not-sent receipt. The journal validates and writes this marker
under one lock, with no preliminary inspection that could fail before the
stop exists. There is no transport dispatch marker or provider call. The
caller must establish that the writer stopped before transport;
this method cannot authenticate that cause. If receipt storage fails, the
no-send marker survives restart as an unresolved stop and blocks dispatch.
A writer retry, a new boundary against the stopped journal, or a later send
under the same intent is blocked. A refusal after transport was entered
cannot be relabeled not-sent.

The boundary does not make the existing writer's gate checks unnecessary.
It does not authenticate a ledger entry, write the after-snapshot destination,
collect provider readback, archive evidence, decide propagation, authorize
rollback, or complete the pilot. The future runner must handle preflight
failure before send, receipt and archive failure, exact evidence destinations,
and restart reconciliation without manufacturing a new execution ID.
The synthetic tests use an in-process fake transport and make no provider
network request. No runtime wiring or scheduler change is included.
