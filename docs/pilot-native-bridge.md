# Private pilot process bridge

The bridge rehearses one invocation over inherited pipes between a native
parent and a dedicated Python child. Its disabled bootstrap can verify pins
and launch a refusal probe. It cannot start a live runner.

## Disabled probe

`createRatelettePilotDisabledBootstrap` requires `enabled: false`. Ordinary
dispatch stops before touching any private path. Explicit preflight checks
the canonical Python interpreter and hash, the source-only package digest,
private input digests and three disjoint durable roots. The source tree
cannot contain symlinks, bytecode caches, native extensions or other files.

The probe starts a fresh Python process with `-I -S -B`, a fixed working
directory, a minimal environment and no shell. Its
`serve_disabled_worker` entry point reads one message and refuses it before
loading operator inputs or writing durable records. No message, environment
variable or file content supplies an enablement option.

## Protocol

The `ratelette.native_pilot_bridge/v1` protocol carries one invocation,
authority observations and a final manual-review or refusal outcome.
Each frame is limited to 8,192 bytes and each attempt to 128 authority
checks. Duplicate JSON keys, extra fields, replayed sequence numbers,
invalid attempt IDs and malformed input fail closed. The parent waits for
the specific child to close, including on cancellation or timeout.

In the synthetic bridge tests, the child checks current authority again
after each reply. An earlier parent observation can become stale during
pipe delivery. Only the test fixture uses a temporary owner file.
The real integration must obtain authority from the authenticated channel,
including current sender and route checks. No such host binding is installed.

The [fixed starter](pilot-native-starter.md) uses a separate effect protocol
to keep record writes and provider submission under the native owner's
control. Do not use the observation bridge as a production writer.
