# Native pilot approval adapter

This source-only adapter accepts a single incoming owner decision for the
[guarded runner](pilot-guarded-runner.md). Ratelette registers no listener,
model tool, HTTP endpoint, scheduler or live provider callback. The native
starter, operator worker and native provider transport refuse live operation.
Only the test suite substitutes fake providers and a synthetic owner.

## Message handling

The OpenClaw host must capture the original message ID, exact plain text,
sender timestamp and local receipt time before asynchronous processing. It
must preserve the original sender, receiver, direct conversation, forwarding
status and single-message status through its durable queue. Combined messages
cannot carry a single-message approval. Missing facts are unknown.

After authenticating the channel and resolving the effective route, the host
would call the adapter before any model or broadcast dispatch. The adapter
checks the account, agent, sender, receiver and direct-chat identity.
It leaves ordinary chat unhandled. Text beginning with an approval-like
phrase belongs to the adapter even when malformed. Refusals are handled
locally and cannot fall through to a model.

Only an exact uppercase command with one ASCII space between fields can
reach the Python handler. Its lowercase 64-character packet hash, stay date
and execution ID must match the decision packet. Variants in case, whitespace,
quotes, extra text, forwarded content, media and batches fail closed.

The JavaScript adapter emits an immutable
`ratelette.native_whatsapp_approval/v1` message. The Python handler checks
every field and rejects unknown keys. A message cannot choose credentials,
files, packet, transport or enablement. These checks alone cannot authenticate
a sender. The trusted host must supply the channel facts and current route.

## Current authority and restart behavior

The runner rechecks operator authority before consuming a decision, inside
the approval-store lock, before reads, around reservation and dispatch, and
after reading the final journal state. A synchronous callback must return
literal `True` after each wait. Missing, failed and asynchronous checks
refuse the attempt. The native process separately guards each requested
[durable effect](pilot-native-effects.md).

A collection already in progress may finish after revocation or expiry.
The native process rechecks the owner and packet window before each
durable write. Loss of authority or expiry before persistence can prevent
it from saving a completed observation or sealing a receipt. Only earlier
markers or a partial record may remain. Preserve those files and reconcile
the attempt manually. A missing receipt cannot establish whether the provider
acted. Never retry, infer success or attempt automatic reversal.

The local runner can seal a `not-sent` result before dispatch. After a
dispatch marker, uncertainty remains `unknown` or unresolved. No outcome
releases a consumed decision.

See the [disabled bootstrap](pilot-native-bridge.md) and the
[fixed starter and test instructions](pilot-native-starter.md). The
[operator guide](pilot-operator-guide.md) describes separate prerequisites
for an actual owner decision.
