# One reserved pilot writer step

`run_reserved_pilot_writer_step` connects an already reserved one-date
journal intent to the existing PriceLabs writer and the single-use
journal-bound transport. It is source-only and has no runtime or scheduler
entrypoint. It does not load or authenticate owner references, create a live
gate, collect provider evidence or authorize a pilot.

The caller must authenticate the private approval package and a separate
exact live pilot approval through a trusted channel. The function checks the
reserved request, gate, plan hash, writer and boundary identities before
calling the writer. The writer performs its own fresh read-only override
check and dual-provider preflight. If it refuses before entering transport,
the boundary durably seals the intent as not-sent. If the transport was
entered, the journal marker and receipt decide the state; any error needs
manual review and is never retried by this function.

A successful 2xx transport response is only accepted-unverified. The
returned result contains no provider body and grants no completion, retry,
rollback or automation authority. The caller still needs immediate and
downstream readback, immutable archive, verification and stop/recovery review.
A failed journal read, stop write or receipt is left for manual reconciliation.
A failed inspection after a send also returns only a bounded review category;
it never calls the writer again or reclassifies the request as not-sent.
