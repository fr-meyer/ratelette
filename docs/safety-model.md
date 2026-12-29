# Safety Model

Ratelette may eventually affect real public prices and booking revenue. The safety model must be built before any production write code.

## Default Mode

Ratelette defaults to read-only and planning-only behavior.

Allowed early behavior:

- collect snapshots;
- normalize evidence;
- compute local price ranges;
- report anomalies;
- generate plans and diffs.

Forbidden early behavior:

- applying PriceLabs date-specific overrides;
- changing Nowistay calendar/rate state;
- editing Airbnb settings;
- sending guest messages or owner-facing external messages;
- writing provider secrets into repo or memory.

## Required Write Gates

Any future production write must require:

- a fresh before-snapshot;
- current remote-state verification;
- listing identity and currency verification;
- local min/max policy validation;
- max movement checks against previous trusted price history;
- human-readable diff;
- machine-readable plan file;
- explicit human approval;
- audit log and after-snapshot;
- rollback or restore evidence when supported by the provider.

## Price Movement Controls

Before a proposed write, Ratelette must compare proposed date-level prices against the most recent trusted state.

The write must warn and require explicit confirmation when:

- absolute movement exceeds the configured threshold;
- percentage movement exceeds the configured threshold;
- near-term available dates move materially;
- the previous snapshot is stale, missing, wrong currency, or from the wrong listing;
- the remote state changed since the plan was generated.

## Override Rationale

Every override needs a reason, for example:

- Airbnb price-tip anchoring;
- seasonal and special-event protections;
- weak weekday;
- orphan gap;
- floor conflict;
- PriceLabs market percentile adjustment;
- manual owner decision.

If PriceLabs exposes date-level notes, Ratelette should write the rationale there after explicit approval. If not, Ratelette must keep its own per-date audit log and may optionally add a listing-level PriceLabs note summarizing the batch.
