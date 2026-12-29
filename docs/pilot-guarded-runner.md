# Guarded supervised pilot runner source

`run_guarded_pilot` connects the packet-bound approval store to the existing
one-date reservation, writer, after archive and manual monitor. It is
disabled by default. `runtime_enabled` is trusted operator configuration;
message text cannot enable it. This source change does not register an agent
tool, CLI command, scheduler or deployed GCP callback.

The future reviewed GCP callback supplies the pinned approval package,
decision packet, exact reason, independently verified route, trusted inbound
metadata, private safety/evidence readers, collector, credentials and three
separate durable roots for approvals, journal and archive. Shared or nested
roots are rejected. Collector identity and credentials must agree with the
packet scope. Original bounds and the retained evidence destination must be
checked against the private approved package by the host operator.

An enabled runner also requires `current_native_authority`, a synchronous
callback to the current native owner. Only literal `True` passes a check.
The runner checks again under the approval-store lock after its scan,
before reads, around reservation and dispatch, and at the final HTTP
boundary. Revocation blocks further activity. Preserve any sealed receipt.
If the native owner cannot seal a receipt after dispatch, the attempt
remains unresolved. The [native effect protocol](pilot-native-effects.md)
describes how the offline rehearsal delegates storage and transport. Both
the starter and native transport remain locked.

The supplied HTTP transport must pin the complete canonical decision packet,
including its hash, execution ID, route and both window endpoints. A transport
from another packet is rejected before approval consumption or provider reads,
even when the two packets have the same request hash and body.
The supplied object is configuration only: its public `request` always refuses
HTTP. The runner creates a private dispatch capability and passes it only to
the journal boundary. That capability is neither stored on the supplied object
nor returned with the result. A retained reference cannot claim it in the
interval between the dispatch marker and the intended delegate call.
The supplied object holds no HTTP opener. The private delegate constructs a
fresh opener for its own exclusive use; changing or attaching opener state to
a retained supplied reference cannot affect that delegate. No production
argument, runtime configuration or environment option injects a write opener.
Synthetic tests replace a private factory using test-only mocks.

The runner performs these bounded steps:

1. Rebuild the exact packet/request from the frozen approved package and
   verify the direct route, one date, currency, execution ID and open window.
2. Validate and durably consume one exact owner message before provider reads.
   Refresh the admission timestamp under the approval-store lock after record
   scanning. Recheck the saved approval and window after storage returns and
   again before the first collection begins.
3. Collect fresh before evidence using the existing pinned GCP collector.
   Retain the completed observation in private storage even if collection
   outlasts the window. Then recheck the window before reservation; expiry
   during collection or retention permits no execution or dispatch. Evidence
   retention never releases the consumed decision or authorizes replay.
4. Assemble the existing safety/evidence gate and reserve the shared one-use
   journal. Bind the approval receipt and before collection hash to its
   execution handle before allowing transport.
5. Repeat pinned override and dual-provider preflight reads. The writer still
   refuses fixed-final overrides, stale/closed/unavailable state and scope
   mismatches. A journal-bound guard rechecks packet/window and private
   approval/before/binding records both before and after the durable dispatch
   marker. The private HTTP delegate binds that exact live guard and invokes it
   after constructing the HTTP request, immediately before opening it. It then
   checks the pinned packet's window with the host clock once more. An unbound
   transport cannot open a request. The private delegate has its own atomic,
   permanent one-attempt claim, including after an unsealed receipt. Its final guard requires
   the bound journal handle to be in `dispatch-unresolved` with the exact request;
   retained public references cannot open HTTP at any journal phase.
6. Attempt the exact request once at the fixed PriceLabs HTTPS origin, with
   proxies disabled, certificate validation and redirects disabled. No raw
   response body is read or retained. A sealed receipt permits the existing
   one-use after observation/archive and manual monitor.
   Authentication, Accept, Content-Type and User-Agent headers are pinned from
   trusted credentials and writer constants. Different or additional headers,
   including Host, are rejected; HTTP uses the pinned copy after validation.

A guard refusal before the dispatch marker seals `not-sent`. Expiry or
failure after a dispatch marker is conservatively sealed as `unknown`, even
if the guard prevented entering the HTTP delegate. Receipt/storage failure
remains unresolved. Every outcome consumes the original decision and plan;
no error path releases them for replay. After reads may finish after the
dispatch window closes because the window controls permission to dispatch.

The returned `GuardedPilotResult` contains hashes, an execution handle and
safe sequence statuses. It grants no verification, completion, retry,
rollback or automation authority. Immediate observations do not prove later
provider propagation. Existing bounded downstream assessment/collection and
restart tools remain separate manual-review steps; this runner installs no
delayed schedule and never authorizes reopening a closed stay.

`tests/test_pilot_runner.py` uses local synthetic helper subprocesses,
synthetic HTTP openers and a socket-connect prohibition. It rehearses durable
consumption before reads, exact request once, before/binding retention,
preflight expiry, dispatch-fsync expiry, expiry or approval tampering during
HTTP request construction, disabled runtime, wrong inputs, before/fixed-final
failures, uncertain transport, redirect/foreign response, rejection and receipt
failure. A separately rebuilt identical packet succeeds; a different execution,
route or window with the same wire request is refused before consumption.
The pre-delegate regression pauses after the durable marker and races retained
references with both matching and changed headers before the legitimate call.
All are refused while one legitimate request succeeds. Separate regressions
require changed authentication or extra Host headers to open no HTTP.
Opener regressions replace the supplied reference before delegate construction
and add an intercepting handler to its retained opener after construction.
Neither receives authentication data or opens HTTP; the private attempt alone
succeeds once. Production construction is checked for independent opener
instances, verified TLS, disabled proxies and blocked redirects.
None of those tests contacts PriceLabs, Nowistay or WhatsApp.

## Host handoff and exact live decision

The [native adapter](pilot-native-ingress.md) is available for offline
rehearsal. Live use still requires authenticated OpenClaw channel hooks
on GCP and proof that the same durable roots survive worker restarts.
Replay actual envelope shapes with synthetic provider transports first.
Do not expose the runner as a generic LLM tool or synthesize trusted
sender fields from text.

The [offline ownership and guest assessment](pilot-assurance.md) explains
the separate evidence needed for a draft, a committed revision and a
comparable guest quote. Retain the original preapproval observation and
compare a fresh read for drift before considering any live integration.

Before a live pilot is proposed, run the configured full GCP suite and
Speculoos validation, satisfy the repository's exact-head review/publication
rules under separate authorization, and verify the private original bounds,
fresh package/evidence and actual route. Create a new packet and short future
UTC window, then render the exact approval request. A development approval is
not this decision. The owner must review its concrete date/min/max/hash/window
and send the exact reply through the existing direct conversation. Any changed
packet needs a new decision. Preserve the resulting sealed records and
perform manual immediate and bounded later readback assessment.

No live packet values were invented for the Mac rehearsal. A current private
GCP package, original bounds and future operating window are required to
produce the actual approval request.
