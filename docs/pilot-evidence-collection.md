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

Nowistay uses the existing GCP helper in its new optional pilot-evidence mode.
This mode accepts only ratelette-nowistay-readonly, the exact configured
https://api.nowistay.com/mcp endpoint, streamable-http, an explicit read-only
property/calendar tool filter, and get_calendar_ari for one positive property ID
and one valid canonical date. Extra arguments and other tools are refused
before the tool call. Existing catalog/tool modes retain their interface.
Calendar years must be positive; Gregorian year zero is refused. If the MCP error flag is present, it must be exactly boolean false before its response can be normalized.
The helper emits a bounded envelope with pinned configuration, exact request
parameters and actual local request start/completion clocks. Credentials and
authorization headers are excluded from the envelope.

The collector forces the dedicated alias in the child environment, bounds
helper time, privately reads its temporary owner-only regular single-link file
without following symlinks, and removes that temporary directory after the read.
It checks provenance scope, chronological/aware timestamps within this collection,
normalization, one returned date and currency before contacting PriceLabs.
Concurrent calls on the same collector return a busy category without another
provider cycle. Failures expose only safe categories and never retry themselves.

## Evidence and limits

The returned CollectedPilotEvidence holds frozen canonical JSON bytes. as_dict
returns a fresh copy; record_hash and per-source/normalized hashes bind those
captured values. Source PriceLabs responses can contain other dates for the
same listing because the existing read API returns a listing calendar. Only the
requested date appears in normalized state. Full source responses are retained
in memory, bounded by the record limit, rather than presented as date-scoped raw
provider output. They contain no bookings or guest messages.

The derived override envelope preserves every returned control on the selected
override and listing-price rows, including unknown fields. It never filters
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
The configured MCP runtime, helper source, GCP clock and process are trusted.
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
rows, credential variants, redirects, HTTP errors, frozen evidence and concurrent
collection. No provider request is part of source validation.
