# PriceLabs Read-Only Connector

Ratelette's first PriceLabs connector is read-only by construction.

Allowed Customer API routes:

- `GET /v1/listings`
- `GET /v1/listings/{listing_id}`
- `GET /v1/listings/{listing_id}/overrides?pms=...`
- `POST /v1/listing_prices`
- `GET /v1/neighborhood_data?pms=...&listing_id=...`

`POST /v1/listing_prices` is included because the existing PriceLabs Customer API helper uses it to request computed prices for listings. It must not be confused with a settings or override write.

Forbidden for this connector:

- min/base/max price writes;
- date-specific override creation, update, or delete;
- PMS/Nowistay/Airbnb writes;
- credential storage;
- committing real provider payloads.

Secrets must be supplied by a runtime profile or environment outside the repository. The connector must never print or store the API key.

Future live refresh callers must also satisfy the shared provider refresh contract in `docs/provider-refresh-contracts.md`.
