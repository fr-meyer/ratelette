# Exact direct WhatsApp pilot approval

`PilotLiveApprovalStore.consume` requires trusted direct-message metadata to
match both the packet route and the independently authenticated channel route.
`PilotWhatsAppRoute` identifies the account, agent, owner sender and bot
receiver. Supply these values from verified host configuration. Test routes
and synthetic phone numbers cannot establish an owner's identity.

The trusted operator setting `RATELETTE_PILOT_ALLOWED_STAY_DATE` must match
the packet's exact stay date in `YYYY-MM-DD` format. A missing, empty or
mismatched value blocks approval. Never derive this setting from a message
or an untrusted request. Closed or unapproved dates remain blocked. Setting
the date alone grants no approval, activates no runtime and changes no live
availability.

`PilotInboundWhatsAppMessage` is a **trusted ingress contract**. Only the
authenticated OpenClaw channel callback may construct it from transport
metadata. Account, agent, sender, receiver, direct-chat sender, chat kind,
from-me flag, forwarding flag and message ID cannot be taken from message
text, an LLM answer, a generic tool argument or a forwarded/group message.
Unknown or missing metadata must be rejected by the host adapter. `sent_at`
comes from channel metadata and `received_at` from the ingress host clock.
The source library checks the supplied values; it does not independently
authenticate WhatsApp or register a channel callback.

The accepted text is exactly:

```text
APPROVE PILOT <packet_hash> <YYYY-MM-DD> <execution_id>
```

The command, sender metadata and both timestamps must match the packet. The
message must be sent and received during its operating window. The host
clock must still be within that window when consuming it. The interval
includes its start and excludes its end, lasts at most ten minutes, and
cannot be overridden with a caller-supplied clock. Generic approval,
development approval, a changed hash/date/execution, outgoing/self-chat,
forwarded/group messages and wrong routes grant no authority. Closed or unapproved
dates remain blocked even with exact command text.

Before any provider read, consumption persists a private immutable record
binding packet, plan, ledger entry and request hashes, date, execution ID,
route, one-use message ID, operating window and timestamps. The shared store
uses descriptor-anchored private storage, exclusive file creation, a process
lock and file/directory fsync. Reopening the same root retains replay
protection. The message ID, packet, plan and execution ID cannot be reused;
a different message or execution ID cannot revive a consumed plan. Partial
or corrupt records stay in place and block further admission. All workers
must use the same durable private root, not per-process temporary roots.

Consumption refreshes `consumed_at` under the private storage lock after scanning
existing decisions and revalidates the complete timestamp interval before writing.
Real lock contention fails immediately; slow storage entry or scans cannot admit
a stale pre-lock timestamp. A write/fsync that finishes after expiry retains the
decision but the runner rechecks its record and window before the first read.

The decision remains consumed if before collection, reservation, dispatch or
archiving fails. Preserve it and reconcile manually. Neither a recorded
decision nor a no-send result authorizes an automatic retry or rollback.

`render_pilot_live_approval_request` prepares a reviewable exact request with
the packet/plan/entry/request hashes, date, listing, PMS, property, currency,
min/max, execution ID, bounded UTC window and exact reply command. It omits
phone numbers, credentials, raw provider evidence and private paths. It
sends nothing and does not consume a decision. Original bounds, private
safety/evidence inputs and the actual host route still require independent
operator verification before presenting a live request.

Synthetic tests in `tests/test_pilot_live_approval.py` cover route/text/time
tampering, frozen packet/package mismatch, excluded dates, replay across
plans and restarts, concurrent store instances, and corrupt/partial storage.
They use synthetic direct metadata and cannot prove live channel identity.
