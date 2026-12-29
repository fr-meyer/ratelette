# Fixed pilot starter and offline tests

The native adapter is unregistered. The JavaScript starter refuses
`enabled: true`, the native POST transport refuses requests and the Python
operator entry point returns before reading any private descriptor. The
release includes no runtime switch. Only isolated tests replace these
locks with mocks and run the protocol against synthetic inputs.

## Test locally

Use Node 24 with its test module mocks and Python 3.10 or later. The
interpreter selector for these tests must be an absolute executable path.
On macOS use a canonical private temporary path below `/private/tmp`.
Run from the repository root.

```sh
export TMPDIR="$(cd /tmp && pwd -P)"
export RATELETTE_NATIVE_REST_TEST_PYTHON="$(command -v python3.13)"
PYTHONPATH=src:tests "$RATELETTE_NATIVE_REST_TEST_PYTHON" -B -m unittest discover -s tests
node --experimental-test-module-mocks --test --test-concurrency=2 tests/native_*.test.mjs
```

The Python tests exercise the guarded runner with synthetic providers, two
workers sharing roots, nine abrupt exits and replay after restart. The
Node tests exercise the JavaScript adapter, real child processes, inherited
locks, cancellation and the REST collector under test-only provider mocks.
No provider credentials or active WhatsApp account are needed.

## Fixed inputs

The starter checks the interpreter, source tree, operator configuration,
route, private input digests and a bounded deadline. In the rehearsal a
single Python child receives directory and lock pairs on descriptors 3
through 8, the operator input on 9, the PriceLabs credential on 10 and
Nowistay credentials on 11. The private configuration pins the packet,
exact request body, approval package, safety report, evidence bundle and
collector. The collector accepts only `listing_id`, `pms`, `property_id`,
`currency`, `timeout_seconds` and `nowistay_credentials`. The last field
pins a private file by path and SHA-256. Its JSON must contain only
`client_id` and `client_secret`. Nowistay access is limited to one property
matching the packet and the `calendar.read` scope.

The incoming message supplies no path, credential, scope, provider origin
or launch configuration. Each [native effect](pilot-native-effects.md)
requires a fresh owner check after any wait. Startup and the worker share
one monotonic deadline. The worker checks it before and after each owner
assertion, even when a synchronous check delays the timeout callback.
Late completion leaves the attempt unresolved and never triggers a retry.
Cancellation waits for child closure and effect settlement before the
parent closes the descriptors.

## Remaining integration checks

The fixed starter deliberately omits `RATELETTE_PILOT_ALLOWED_STAY_DATE`
from its worker environment. Only test fixtures supply a synthetic date.
A future integration would need an independently authorized host policy
for the exact stay date. Incoming messages cannot set that policy.

The selected OpenClaw build must supply original single-message facts and
an authenticated `claimInboundMessage` callback with a live
`executeCurrentEffect` capability. These interfaces are absent from the
Ratelette package. Check the selected host source and compiled worker,
then rehearse with fake providers under the deployment UID and GID on the
actual mounted roots, with competing workers and gateway restarts.
A separate release review, activation decision and a fresh packet-bound
owner command are required before any live attempt.
