# Read-only pilot evidence collection

GcpPilotEvidenceCollector prepares one before or after observation for one
configured listing/PMS, Nowistay property, currency and canonical date. It makes
read-only calls and returns frozen in-memory evidence with source bodies,
normalized states, untouched override controls, request timestamps and hashes.
No live apply command, approval, journal reservation, permanent evidence file,
runtime rollout, scheduler or delivery is introduced.

## Provider boundaries

PriceLabs uses the canonical HTTPS customer API origin, a default verifying TLS
context, no proxy and no redirects. The client permits only the configured
listing detail GET, one-listing listing_prices POST (a read API), and that
listing/PMS overrides GET. Prices are collected before stored overrides so the
two observations retain their true timestamps. Other listings, PMS values,
routes, request bodies, redirects, partial/non-200 responses, non-JSON data,
duplicate JSON keys and responses over 1 MiB are refused. HTTP error bodies are
closed without reading or exposing them.

Before normalization or retention, every raw PriceLabs container is checked.
Listing details accept one listing (the observed listings wrapper or a direct
record) with matching ID/PMS; price groups accept exactly one matching group
under the observed top-level list or data wrapper, with exactly one data/prices
calendar. Stored overrides accept only the overrides container and optional
matching scope metadata. Every optional listing/property/PMS identifier in
every row must match, including rows on dates other than the requested date.
Extra sibling containers, foreign records, nested values and unsupported fields
fail closed. Listing metadata and calendar/control fields follow the observed
read API schemas; schema extensions need explicit review. Accepted controls
are preserved verbatim, never removed to manufacture verification success.

Nowistay uses the existing GCP helper in its new optional pilot-evidence mode.
This mode accepts only ratelette-nowistay-readonly, the exact configured
https://api.nowistay.com/mcp endpoint, streamable-http, an explicit read-only
property/calendar tool filter, and get_calendar_ari for one positive property ID
and one valid canonical date. Extra arguments and other tools are refused
before the tool call. Existing catalog/tool modes retain their interface.
Calendar years must be positive; Gregorian year zero is refused. If the MCP error
flag is present, it must be exactly boolean false before normalization.

Pilot mode constructs the native OpenClaw streamable HTTP transport, preserving
its existing OAuth, TLS and destination policy. It wraps the installed MCP SDK
native wrapper's cleanupFetch hook and the inner SDK-facing _fetch hook before
connection or tool calls. Both paths are capped independently; safety does not
depend on the wrapper continuing to delegate through cleanupFetch. Direct SDK
transports use their _fetch slot. All known slots are guarded before use: declared oversized bodies
are canceled immediately, and chunked JSON or SSE bodies are capped at 1 MiB
before the SDK parser can materialize them. Missing or changed transport hooks
fail closed; there is no uncapped fallback. This is deliberately tied to the
reviewed installed SDK transport interface and must be rechecked on upgrades.
The installed OpenClaw lifecycle wrapper is composition rather than SDK
inheritance. An isolated dependency check exercises the extracted production
runtime factory against the deployed image, using synthetic initialization/tool
responses and oversized streams with all external network disabled. No gateway
process or credential store is mounted into that test.
The post-serialization envelope limit remains an additional check. The output
file is created exclusively with owner-only permissions, refusing overwrite.
The helper emits a bounded envelope with pinned configuration, exact request
parameters and actual local request start/completion clocks. Credentials and
authorization headers are excluded from the envelope.

The collector forces the dedicated alias in the child environment, bounds
helper time, privately reads its temporary owner-only regular single-link file
without following symlinks, and removes that temporary directory after the read.
It checks provenance scope, chronological/aware timestamps within this collection,
the complete raw ARI schema, one property/date and currency before contacting
PriceLabs. The raw body must contain only property_id, start_date, end_date and
one days row. MCP wrappers permit only content, structuredContent and isError;
any text content must be one JSON block matching structuredContent when both
are present. Calendar row fields are allowlisted and typed; numeric fields,
boolean controls, currency and bounded restriction/status enums cannot carry
arbitrary free text. Extra properties, dates, bookings, messages, unknown row
fields, annotations, nested values or mismatched representations are refused
rather than retained alongside a valid normalized row.
Concurrent calls on the same collector return a busy category without another
provider cycle. Failures expose only safe categories and never retry themselves.

## Evidence and limits

The returned CollectedPilotEvidence holds frozen canonical JSON bytes. as_dict
returns a fresh copy; record_hash and per-source/normalized hashes bind those
captured values. Source PriceLabs responses can contain other dates for the
same listing because the existing read API returns a listing calendar. Only the
requested date appears in normalized state. PriceLabs source responses are retained in memory, bounded by the record limit,
rather than presented as date-scoped raw output. Nowistay raw evidence is
strictly one property/date under the accepted ARI schema; unsupported provider
schema extensions fail closed instead of being silently dropped.

The derived override envelope preserves every returned control on the selected
override and listing-price rows, within the accepted complete raw schema. Unsupported fields reject the whole
collection. It never filters
away controls to manufacture min/max-only certification. Unsupported shape,
missing or duplicate requested rows fail closed. Existing verification/recovery
gates remain responsible for rejecting extra controls or uncertain prices.

JSON is copied, bounded and rejects nonfinite values, duplicate object keys,
deep nesting and conventional credential names including nested JSON text
blocks. This is an extra guard, not a detector of arbitrary secret values or
unconventional field names. The trusted collector/operator must still ensure
source responses are suitable for private evidence storage.

The Nowistay receipt proves which local configuration/tool/request this trusted
helper used; it is not a provider-signed receipt or independent TLS peer audit.
The native MCP transport factory, SDK, helper source, GCP clock and process are trusted.
The phase is a caller-supplied label, not proof of dispatch order or causality.
source_authentication_proven stays false pending reviewed end-to-end runner
binding. All write, retry, rollback, pilot-completion and automation authority
flags stay false.

## Remaining integration

This source component has not been rolled into the live immutable runtime.
A future reviewed runner must bind collection scope and order to the exact
owner-approved plan, journal, before/after paths and private archive; check
freshness at the actual execution boundary; and preserve raw controls. A new
exact owner approval is required for a live pilot or recovery operation.
Price, availability, minimum stay and reopening a closed stay remain separately gated.

Synthetic GCP tests cover the pinned provider policy, request scope, timestamps,
safe failures, file bounds/permissions/link defenses, wrong/missing/duplicate
rows, complete listing-detail/price-group/override scope, credential variants, redirects, HTTP errors, frozen evidence and concurrent
collection. Regression tests also combine otherwise valid ARI with private
sibling fields and use synthetic chunked/declared-oversized JSON/SSE responses to
verify cancellation before a parser can consume the full body, including a
compatible-looking wrapper whose SDK fetch deliberately bypasses cleanupFetch. No provider
request is part of source validation.
