# Native pilot records and transport

The [fixed starter](pilot-native-starter.md) binds three directories for the
consumed decision, execution journal and evidence archive. The child borrows
directory and lock descriptors and acquires a nonblocking exclusive lock on
each existing `.lock` file. The parent holds the shared descriptions until
the child and all submitted effects settle. The child never unlocks those
descriptions. An interrupted attempt cannot silently release its records
for reuse.

Each request uses a bounded private frame with an attempt ID and a sequence
number. These fields detect replay. The host must separately recheck its
current authenticated route through `executeCurrentEffect`. The JavaScript
assertion callback must synchronously return `undefined` or throw. Booleans,
promises and other values stop the operation. An observation
reply grants no permission for a later write. The Python runner rejects a
mix of native and local stores.

## Durable writes

The native process checks the record name, role, packet and execution
identity before writing. New immediate evidence uses archive schema v2.
Reading older archives remains the responsibility of the existing archive
reader. On Linux, operations use held directory descriptors through
`/proc/self/fd`, exclusive no-follow creation, file and directory sync, and
checks of the root and lock identities. Partial records remain in place.
macOS supports descriptor tests but refuses production record writes.

## Transport

The native HTTP transport is locked in this release. Under test-only module
mocks, a submission must match the exact approved body and route. The native
process rereads the committed decision, before observation, binding, intent
and dispatch marker, checks the owner again and consumes its single attempt.
The packet's start is rounded up to the first whole millisecond and the end
rounded down to prevent an out-of-window submission. The client pins the
PriceLabs origin, path and headers and retains only the response status.

Tests exercise the request constructor with mocked HTTPS, cancellation
through request closure, incomplete responses and owner loss. They also
exercise private file descriptors, restart and partial record retention.
Unresolved dispatch requires manual investigation. No result authorizes
retry, rollback or a new date.
