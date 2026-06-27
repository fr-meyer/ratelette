# PriceLabs Write Contract

This document is the Ratelette contract for future PriceLabs writes. It is not an approval to run live writes.

Verified on 2026-06-23 against:

- PriceLabs Customer API overview: `https://help.pricelabs.co/portal/en/kb/articles/pricelabs-api`
- PriceLabs Customer API SwaggerHub JSON: `https://api.swaggerhub.com/apis/Customer_API/customer_api/1.0.0-oas3`
- PriceLabs PMS integration overview: `https://help.pricelabs.co/portal/en/kb/articles/building-an-integration-with-pricelabs`

## API Surface Choice

Ratelette is operating as a customer-account automation tool, not as a PMS/channel-manager integration. The write candidate for date-level price changes is therefore the Customer API date-specific override route, not the PMS integration `/calendar` route.

The PMS integration API is different: it uses integration credentials, `/integration`, `/listings`, `/calendar`, `/get_prices`, `/reservations`, and PMS-hosted callback URLs. That flow is for systems integrating with PriceLabs as a PMS/vendor. Ratelette must not implement that integration path unless Example Owner separately approves a PMS-integration project.

## Date-Specific Override Write Candidate

Official Customer API route:

```text
POST https://api.pricelabs.co/v1/listings/{listing_id}/overrides
```

Required transport:

- header: `X-API-Key`
- content type: `application/json`
- path: `listing_id`
- body field: `pms`
- body field: `overrides`

Supported per-date override fields from the public Swagger spec:

- `date`: ISO date such as `2026-12-24`
- `price`: fixed price or percentage override value
- `price_type`: `fixed` or `percent`
- `currency`: currency code, required by Ratelette for fixed-price writes
- `min_stay`
- `min_price` and `min_price_type`
- `max_price` and `max_price_type`
- `base_price`
- `check_in_check_out_enabled`
- `check_in`
- `check_out`
- `reason`

Ratelette v1 live apply may only use:

- `date`
- `price`
- `price_type: fixed`
- `currency`
- `min_price` with `min_price_type: fixed`
- `max_price` with `max_price_type: fixed`
- `reason`

The fixed `price` must sit inside the approved local `min_price` / `max_price`
range whenever those fields are supplied. The other override fields are
explicitly out of scope for the first writer and must be rejected unless a later
PR expands the contract.

A fixed New Final Price write must also carry date-level Airbnb price-tip
evidence, similarly strong guest-side evidence, or an explicit owner exception.
If a date only has local range evidence, Ratelette should not set the DSO
`price` field. It should set/maintain local min/max bounds only.

For a no-tip correction where a date should keep only local min/max bounds,
Ratelette should omit both `price` and `price_type`, while sending fixed
`min_price` / `max_price` in the same request. Live evidence on 2026-06-26
showed that PriceLabs rejects `price: 0` without `price_type` for this
min/max-only shape with HTTP 400.

This min/max-only payload is not a delete/rollback path. If preflight sees an
existing fixed final price, the run must stop for a separate approved handling
path instead of assuming the min/max-only payload will clear it. Readback must
verify that fixed min/max fields remain present and then classify the final-price
state:

- `minmax-only-verified`: no fixed final price appears in readback.
- `floor-clamp-verified`: computed/customized price is below `min_price`, and
  final/listing price equals `min_price`.
- `minmax-readback-ambiguous`: `listing_prices.price == min_price` or GET
  overrides echo `price == min_price` without breakdown proof. This is not a
  pass, but it is also not proof of a forbidden fixed final override.
- `fixed-final-present`: readback shows a price value that is not explained by
  the local min floor.

If readback is ambiguous or still shows an unexplained fixed final price, stop;
do not run delete/recreate without a separate package and approval.

## Read-After-Write Evidence

Every future live PriceLabs write must immediately produce after-snapshot evidence. The minimum read-after-write checks are:

1. `GET /v1/listings/{listing_id}/overrides?pms=<pms>` to fetch date-specific overrides.
2. `POST /v1/listing_prices` with the same listing and date range to fetch the effective PriceLabs listing prices.

The after-snapshot artifact must store:

- requested plan ID and plan hash;
- write request hash;
- provider response status/body metadata, with secrets redacted;
- override rows returned for the exact dates, including `price`, `min_price`, and `max_price` when approved;
- effective price rows returned for the exact dates;
- pass/fail comparison against the approved target prices;
- unresolved mismatch list requiring manual review.

For `POST /v1/listing_prices`, PriceLabs documents `price` as the recommended
PriceLabs price and `user_price` as the last seen PMS price (`-1` when the day is
unavailable). Therefore read-after-write pass/fail must compare the effective
`price` row and downstream PMS/ARI evidence. `user_price` is informational
PMS-last-seen context only and must not be used as current-rate proof or as
floor-clamp breakdown proof.

Readback should retry the API on a timed loop before asking Example Owner for any UI
action. If API read-after-write evidence cannot be collected or does not
converge after the configured retries, the apply result is unresolved and no
further write may run in the same batch. Manual PriceLabs UI save/refresh or
Sync Now is a fallback evidence step only after repeated API mismatch or
non-convergence.

Observed PriceLabs quirk: after min/max-only writes, GET readback may echo
`price == min_price` in some states. Verification must not treat that echo alone
as a hard failure; it needs either breakdown evidence for a floor clamp or an
explicit unresolved/ambiguous result.

## Delete/Rollback Candidate

The Customer API also exposes:

```text
DELETE https://api.pricelabs.co/v1/listings/{listing_id}/overrides
```

with body fields `pms`, `overrides: [{date: ...}]`, and optional `update_children`.

Ratelette must not implement automated rollback in the first writer. It may generate rollback evidence and manual instructions only. A rollback automation PR would need separate explicit approval.

## Scope Limits

Public Customer API docs identify API use charges per synced listing but do not publish rate limits in the fetched public spec. Ratelette must therefore impose conservative local limits before live apply:

- one listing per live apply run;
- exact date list from the approved execution envelope only;
- default maximum of 7 date cells per live apply run until a production pilot raises it;
- fixed prices only;
- date-level fixed local min/max fields when present in the approved range model;
- no `update_children` by default;
- no delete/rollback automation.

The first production pilot should be smaller than the default maximum unless Example Owner explicitly approves otherwise.

## Error Handling Contract

The public Swagger spec documents success responses, and some read routes document common `400`, `404`, or `500` statuses. The date-specific override write route exposes a `200` success response in the public spec but does not enumerate a full error model.

Ratelette must therefore treat every non-2xx response as a failed write and capture:

- HTTP status;
- response body excerpt, redacted;
- request ID/header metadata if present;
- target listing/date cells affected by the failed request;
- whether read-after-write evidence was skipped or failed.

Partial success must be treated as unresolved unless the provider response and read-after-write evidence prove exactly which date cells changed.

## Forbidden Until Later Approval

The first write-capable machinery must still forbid:

- live writes without a separate explicit Example Owner approval for the run;
- provider writes from chat text or raw LLM output;
- storing API keys in repo files, memory notes, chat logs, generated artifacts, or Speculoos metadata;
- generic HTTP invocation tools as a writer;
- changing listing-level base/min/max prices via `POST /v1/listings`;
- `price_type: percent`;
- min-stay, base price, check-in, check-out, child-listing updates, or percentage min/max overrides;
- rollback automation;
- production pilot execution without fresh explicit approval.
