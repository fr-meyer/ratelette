# Bounded reserved pilot sequence

`run_reserved_pilot_sequence` is source-only coordination for one already
reserved, one-date journal intent. The trusted caller supplies the pinned
private approval package, retained before observation, exact live write gate,
journal-bound transport, writer, read-only collector and private archive. The
caller must authenticate the owner references and a separate exact live pilot
approval through a trusted channel. This function cannot establish that
authority and has no CLI, scheduler or runtime entrypoint.

Before calling the writer, it rechecks the exact package, fresh before
observation, collection hash, journal phase, writer-bound transport and
collector scope. A mismatch blocks before any transport call. The existing
writer then performs its own fresh override read and dual-provider preflight.
One journal-bound writer attempt records dispatch before transport. A
pre-transport refusal is durably sealed as not-sent; an uncertain transport
or receipt remains unresolved and is never retried.

A sealed outcome permits one read-only after observation. The archive records
an attempt before the provider reads, so a failed read or archive requires
manual reconciliation instead of another automatic collection. A successful
archive is inspected by the existing monitor. The returned assessment is
always manual review, including when the provider accepted a request or the
after state appears matched. It returns only safe status categories and no
provider response body, private path, write authority, retry, rollback,
pilot-completion or automation authority.

Synthetic tests exercise accepted-unverified, preflight not-sent, pre-send
binding refusal, receipt failure after a fake send, and after-collection
failure. They make no provider network request. The
[guarded runner source](pilot-guarded-runner.md) now supplies a packet-bound
owner-message gate and the sequence orchestration. Native GCP ingress
registration/authentication proof, production downstream readback, exact live
approval and live execution still require separate work and authorization.
Rollback and reopening a closed stay receive no authority here.

Operator stop and restart decisions are summarized in [the one-date pilot operator guide](pilot-operator-guide.md).
