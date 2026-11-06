# PriceLabs Read-Only Connector

Ratelette's first PriceLabs connector is read-only by construction.

Allowed Customer API routes:

- `GET /v1/listings`
- `GET /v1/listings/{listing_id}`
- `GET /v1/listings/{listing_id}/overrides?pms=...`
- `POST /v1/listing_prices`
- `GET /v1/neighborhood_data?pms=...&listing_id=...`

`POST /v1/listing_prices` is included because the existing PriceLabs Customer API helper uses it to request computed prices for listings. It must not be confused with a settings or override write.

PriceLabs' public Customer API spec defines the important per-date fields as:

- `price`: the price recommended by PriceLabs;
- `user_price`: the last seen price on the PMS, with `-1` meaning the day is unavailable;
- `uncustomized_price`: the uncustomized PriceLabs price.

Ratelette must use `price` as the effective PriceLabs row for downstream
verification. `user_price` is retained as PMS last-seen context only; it is not
proof of a current downstream rate and must not be used as floor-clamp proof.

Forbidden for this connector:

- min/base/max price writes;
- date-specific override creation, update, or delete;
- PMS/Nowistay/Airbnb writes;
- credential storage;
- committing real provider payloads.

Secrets must be supplied by a runtime profile or environment outside the repository. The connector must never print or store the API key.

Future live refresh callers must also satisfy the shared provider refresh contract in `docs/provider-refresh-contracts.md`.

## Live Snapshot CLI

`ratelette snapshot --pricelabs-live` is the first live-capable caller. It is still read-only:

```bash
ratelette snapshot \
  --pricelabs-live \
  --listing "$PRICELABS_LISTING_ID" \
  --pms channex \
  --observed-at 2026-06-22T10:00:00Z \
  --pricelabs-api-key-env PRICELABS_API_KEY \
  --pricelabs-auth-profile pricelabs:le-reubell \
  --pricelabs-auth-profiles-path ~/.openclaw/agents/main/agent/openclaw-agent.sqlite \
  --openclaw-config-path ~/.openclaw/openclaw.json \
  --output-current-prices private/current-prices.csv \
  --output-state private/pricelabs-state.json \
  --format json
```

Safety rules:

- the API key is read first from the named environment variable;
- if the environment variable is absent and `--pricelabs-auth-profile` is supplied, Ratelette resolves the OpenClaw SecretRef-backed auth profile from the canonical per-agent SQLite store just in time and passes the key only in memory to the PriceLabs client;
- older OpenClaw `auth-profiles.json` inputs remain supported; when that retired path is missing beside a canonical `openclaw-agent.sqlite`, Ratelette automatically reads the SQLite sibling;
- generated OpenClaw scheduler requests include the `pricelabs:le-reubell` auth profile and auth/config paths by default, so isolated cron jobs do not require a long-lived exported `PRICELABS_API_KEY`;
- each installed scheduler command carries a reviewed SHA-256 outside the mutable request artifact; execution recomputes that digest over the complete provider scope, plan summary, credential names, commands, and outputs before any provider call;
- missing credentials fail closed and print only the environment variable or auth profile name, never the value;
- the caller asserts the PriceLabs provider refresh contract before invoking PriceLabs;
- state JSON and normalized current-price CSV outputs are caller-selected private paths;
- stdout JSON omits the raw provider snapshot; the full state file may contain provider payload details and must stay private;
- the command does not add an `apply` flow and cannot create, update, or delete PriceLabs overrides.
