# GCP Live Preflight Reader

`GcpLivePreflightReader` supplies fresh normalized state from PriceLabs and Nowistay
to the existing preflight gate. It makes read-only calls only. It does not approve a
change, create execution authority, or invoke a provider write.

The reader is pinned at construction to one listing, PMS, positive Nowistay property
ID, and currency. Each call must request one to seven unique canonical dates for the
same listing and PMS.

For every requested date, the reader calls `NowistayClient.calendar` for an exact
one-day window. The client can exchange client credentials only for `calendar.read`
and can then call only the fixed public calendar GET route. The PriceLabs side uses
its read-only Customer API snapshot with no reason or neighbourhood expansion.

Both providers must return exactly one normalized row per requested date. Any missing,
duplicate, cross-scope, stale, closed, restricted, malformed, or ambiguous result
fails closed before the writer transport boundary. Provider details are replaced by
safe error categories.
