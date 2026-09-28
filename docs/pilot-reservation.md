# Prepare one private pilot journal intent

`reserve_pilot_prepared_intent` is source-only coordination for a future
one-date pilot. It reconstructs the exact min/max-only request from the
approved plan, checks the fresh before observation and pinned private
safety/evidence inputs, and compares the caller-supplied live gate to the
approved ledger entry and prepared gate report. It then reserves one private
journal intent. The returned handle, batch and report grant no send authority.

The caller must separately authenticate the owner-supplied hashes and the
live pilot gate. This function cannot attest their origin. It does not
contact a provider, instantiate a writer or transport, dispatch, retry,
collect after evidence or mark a pilot complete.

A reservation consumes the plan and execution ID. If a journal write fails
partway, its partial record remains and the function returns a safe error;
it never clears, repairs or automatically retries that intent. The later
runner must perform the writer's fresh dual-provider preflight, use the
journal-bound one-use dispatch boundary, retain after readback and archive,
and follow manual stop/recovery rules.
